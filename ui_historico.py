"""
ui_historico.py — HTML del Histórico de Cargas (v5.62: Histórico v5.61 y Liquidación como bandeja).

Solo arma texto HTML/CSS; no lee ni escribe el Sheet. Mismo lenguaje visual que Tránsito:
encabezado con los logos (ui_encabezado), selector con el degradado azul → turquesa de las
categorías, tarjetas KPI de color sólido (clases kpi-*), dona por país con PALETA_PAISES y la
lista con encabezado en degradado, etiqueta de empresa y franja de color a la izquierda.
Un dato que no se llenó en Tránsito queda vacío (nunca «sin dato»).
"""

from __future__ import annotations

import html

import pandas as pd

from logica import PALETA_PAISES
from sheets_io import (COL_BL, COL_DESC, COL_PAIS, EMPRESA_ANTILLANA, EMPRESA_MOTOR_IBERICO,
                       EMPRESA_TECNICARIBE, MESES_ES_CORTO, NO_ESPECIFICADO)

AZUL, TURQUESA, INDIGO, VERDE, ROJO = "#2E86DE", "#17A2B8", "#5C6BC0", "#2E7D32", "#D7263D"
AMBAR, GRIS = "#B7791F", "#6B7280"
DEGRADADO = f"linear-gradient(90deg,{AZUL},{TURQUESA})"
ANCHO_ACCIONES = "12rem"

# Empresa, BL, Descripción, Origen, Recibido, días, Estado.
COLUMNAS = ("minmax(0,1.35fr) minmax(0,1.25fr) minmax(0,1.5fr) minmax(0,1fr) minmax(0,.95fr) "
            "minmax(0,.85fr) minmax(0,1.15fr)")

_SEL = '.st-key-hist_flujo div[data-testid="stButtonGroup"] button'
CSS = f"""<style>
{_SEL}{{background:#EEF5FC !important;border:1px solid #D3E3F6 !important;color:#1E4E8C !important;font-weight:600 !important}}
{_SEL}:hover{{background:#DFEBFA !important;border-color:#B9D4F1 !important;color:#0C447C !important}}
{_SEL}[aria-checked="true"],{_SEL}[data-testid="stBaseButton-segmented_controlActive"],{_SEL}[kind="segmented_controlActive"]{{
  background:{DEGRADADO} !important;color:#fff !important;border:1px solid {AZUL} !important;font-weight:700 !important;
  box-shadow:0 2px 8px rgba(46,134,222,.28) !important}}
{_SEL}[aria-checked="true"] p,{_SEL}[data-testid="stBaseButton-segmented_controlActive"] p,{_SEL}[kind="segmented_controlActive"] p{{color:#fff !important}}
.hi-kpis{{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:16px;margin:.2rem 0 .9rem}}
@media (max-width:900px){{.hi-kpis{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
.hi-graf{{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:16px;margin-bottom:.6rem}}
@media (max-width:900px){{.hi-graf{{grid-template-columns:1fr}}}}
.hi-kpis .kpi-card{{padding:12px 10px;min-height:118px}}
.hi-kpis .kpi-label{{min-height:2.9em;line-height:1.35;display:flex;align-items:center;justify-content:center;margin-bottom:4px}}
.hi-spark{{display:block;width:104px;height:26px;margin-top:8px}}
.hi-bx{{background:#fff;border:1px solid #E5E7EB;border-radius:14px;padding:16px 18px;box-shadow:0 1px 3px rgba(17,24,39,.06);
  display:flex;flex-direction:column;align-items:center;text-align:center}}
.hi-bx h4{{margin:0 0 10px;padding:0;font-size:.75rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#6B7280;text-align:center}}
.hi-bx h4 a{{display:none}}
.hi-area{{position:relative;width:100%;height:180px}}
.hi-area svg{{position:absolute;left:0;top:0;width:100%;height:150px}}
.hi-meses{{position:absolute;inset:0;display:flex}}
.hi-mes{{flex:1;position:relative}}
.hi-mes b{{position:absolute;left:0;right:0;font-size:.75rem;color:#374151}}
.hi-mes i{{position:absolute;left:50%;width:11px;height:11px;margin:-6px 0 0 -6px;border-radius:50%;background:#fff;border:3px solid {AZUL};box-sizing:content-box}}
.hi-mes i.act{{border-color:{TURQUESA};background:{TURQUESA}}}
.hi-mes span{{position:absolute;left:0;right:0;bottom:2px;font-size:.75rem;color:#6B7280}}
.hi-dona-caja{{display:flex;flex:1;align-items:center;justify-content:center;gap:22px;flex-wrap:wrap}}
.hi-dona{{width:128px;height:128px;border-radius:50%;display:flex;align-items:center;justify-content:center}}
.hi-dona span{{width:90px;height:90px;border-radius:50%;background:#fff;display:flex;align-items:center;justify-content:center;font-size:1.7rem;font-weight:800;color:#111827}}
.hi-leg{{display:flex;flex-direction:column;gap:4px;font-size:.85rem;color:#374151;text-align:left}}
.hi-leg i{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:7px}}
.hi-kpis>:last-child:nth-child(odd){{grid-column:auto}}
@media (max-width:900px){{.hi-kpis>:last-child:nth-child(odd){{grid-column:1/-1}}}}
[class*="st-key-hfranja"] [data-testid="stMarkdownContainer"] p,[class*="st-key-hfranja"] [data-testid="stCaptionContainer"]{{text-align:center}}
[class*="st-key-hfranja"] .hi-cot{{justify-content:center}}
[class*="st-key-hfranja"] [data-testid="stHorizontalBlock"]{{justify-content:center}}
[class*="st-key-hfranja"] [data-testid="stColumn"]:last-child:not(:has([data-testid="stElementContainer"])){{display:none}}
[class*="st-key-hist_busca"] [data-testid="stWidgetLabel"],[class*="st-key-hist_periodo"] [data-testid="stWidgetLabel"]{{justify-content:center;width:100%}}
[class*="st-key-hist_busca"] input{{text-align:center}}
[class*="st-key-hist_cuenta"] [data-testid="stCaptionContainer"]{{text-align:center}}
[class*="st-key-hist_resumen"] summary{{display:flex;justify-content:center}}
[class*="st-key-hist_resumen"] summary>span{{display:flex;justify-content:center;width:100%}}
[class*="st-key-hist_resumen"] summary>span>div{{flex:0 0 auto;width:auto}}
[class*="st-key-hist_anio"] [data-testid="stWidgetLabel"]{{justify-content:center;width:100%}}
.hi-vacio{{color:#9CA3AF;font-size:.85rem;margin:0}}
[class*="st-key-hlista"]{{background:#fff;border:1px solid #E5E7EB;border-radius:14px;overflow:hidden;
  box-shadow:0 1px 3px rgba(17,24,39,.06);gap:0}}
[class*="st-key-hlista"] [data-testid="stElementContainer"]{{margin-bottom:0}}
[class*="st-key-hlista"] [data-testid="stMarkdownContainer"],[class*="st-key-hlista"] [data-testid="stMarkdown"]{{margin:0 !important}}
[class*="st-key-hlista"] [data-testid="stMarkdownContainer"]>div{{margin:0}}
[class*="st-key-hlista"] [data-testid="stVerticalBlock"]{{gap:0}}
[class*="st-key-hrow"] [data-testid="stHorizontalBlock"]{{gap:0;align-items:center;flex-wrap:nowrap;border-top:1px solid #EEF2F6}}
[class*="st-key-hrow"] [data-testid="stColumn"]:first-child{{flex:1 1 auto;min-width:0}}
[class*="st-key-hrow"] [data-testid="stColumn"]:last-child{{flex:0 0 {ANCHO_ACCIONES};min-width:{ANCHO_ACCIONES}}}
[class*="st-key-hrowsel"] [data-testid="stHorizontalBlock"]{{background:#F5F9FF}}
[class*="st-key-hacc"] [data-testid="stHorizontalBlock"]{{gap:2px;border:none;justify-content:center}}
[class*="st-key-hacc"] [data-testid="stColumn"]{{flex:0 0 auto !important;min-width:0 !important;width:auto !important}}
[class*="st-key-hacc"] button{{width:2rem;height:2rem;min-height:2rem;padding:0;border-radius:8px;color:#848E9E;
  border:1px solid transparent;background:transparent}}
[class*="st-key-hacc"] button:hover{{background:#F3F4F6;color:#4B5563;border-color:#E5E7EB}}
[class*="st-key-hbrev_on"] button{{background:#FDECEE !important;color:{ROJO} !important;border-color:#F3B4BC !important}}
[class*="st-key-hbed_on"] button{{background:#E6F1FC !important;color:{AZUL} !important;border-color:#BFD8F0 !important}}
[class*="st-key-hbliq"] button{{width:6.4rem;font-weight:700;border:1px solid #D1D5DB;background:#fff;color:#374151;white-space:nowrap}}
[class*="st-key-hbliq"] button p{{font-size:.8rem;white-space:nowrap}}
[class*="st-key-hbliq"][class*="_pend_"] button,[class*="st-key-hbliq"][class*="_pend_"] button:hover{{background:{VERDE};border-color:{VERDE};color:#fff}}
[class*="st-key-hbliq_on"] button{{background:#E8F5E9 !important;color:{VERDE} !important;border-color:#A5D6A7 !important}}
.hi-enc,.hi-fila{{display:grid;grid-template-columns:{COLUMNAS};gap:10px;align-items:center;text-align:center}}
.hi-enc{{background:{DEGRADADO};color:#fff;font-size:.69rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;
  padding:12px 18px}}
.hi-enc.admin{{position:relative;padding-right:calc(18px + {ANCHO_ACCIONES})}}
.hi-enc.admin::after{{content:"Acciones";position:absolute;right:0;top:50%;transform:translateY(-50%);width:{ANCHO_ACCIONES};text-align:center}}
.hi-fila{{padding:12px 18px;font-size:.88rem;color:#1E293B;border-left:4px solid var(--b)}}
.hi-fila .bl{{font-weight:700;color:#111827;overflow-wrap:anywhere}}
.hi-badge{{display:inline-block;padding:3px 11px;border-radius:999px;font-size:.73rem;font-weight:700;color:#fff;white-space:nowrap}}
[class*="st-key-hfranja_rev"],[class*="st-key-hfranja_ed"],[class*="st-key-hfranja_liq"]{{border-radius:10px;padding:10px 14px;margin-top:.6rem}}
[class*="st-key-hfranja_rev"]{{background:#FFF8F8;border:1px solid #F3B4BC}}
[class*="st-key-hfranja_ed"]{{background:#F3F9FE;border:1px solid #BFD8F0}}
[class*="st-key-hfranja_liq"]{{background:#F6FBF6;border:1px solid #A5D6A7}}
[class*="st-key-hfranja_liq"] button[kind="primary"]{{background:{VERDE} !important;border-color:{VERDE} !important}}
.hi-cot{{display:flex;flex-wrap:wrap;gap:8px;margin:.35rem 0 .6rem}}
.hi-cot span{{display:inline-flex;gap:6px;align-items:baseline;padding:4px 11px;border-radius:999px;font-size:.78rem;
  font-weight:600;border:1px solid #E5E7EB;background:#F3F4F6;color:#6B7280}}
.hi-cot span b{{font-weight:800}}
.hi-cot .ok{{background:#E8F5E9;border-color:#A5D6A7;color:#1B5E20}}
.hi-cot .falta{{background:#FDECEE;border-color:#F3B4BC;color:#B3172B}}
[class*="st-key-hfranja_rev"] button[kind="primary"]{{background:{ROJO} !important;border-color:{ROJO} !important}}
/* v5.62: Liquidación como bandeja (lista a la izquierda, ficha a la derecha) */
[class*="st-key-hist_bdj_lista"],[class*="st-key-hist_bdj_ficha"]{{background:#fff;border:1px solid #E5E7EB;border-radius:14px;
  box-shadow:0 1px 3px rgba(17,24,39,.07);padding:12px}}
[class*="st-key-hist_bdj_ficha"]{{padding:22px;text-align:center}}
[class*="st-key-hist_bdj_ficha"] [data-testid="stMarkdownContainer"] p{{text-align:center}}
[class*="st-key-hist_bdj_ficha"] [data-testid="stHorizontalBlock"]{{justify-content:center}}
[class*="st-key-hist_bdj_scroll"]{{gap:.3rem}}
[class*="st-key-hbdj_"] button{{justify-content:flex-start;text-align:left;border:1px solid #EEF2F6;border-left:4px solid {GRIS};
  border-radius:8px;background:#fff;color:#111827;padding:7px 12px}}
[class*="st-key-hbdj_"] button>div{{justify-content:flex-start;width:100%}}
[class*="st-key-hbdj_"] button p{{text-align:left;font-size:.84rem;line-height:1.45}}
[class*="st-key-hbdj_ok_"] button{{border-left-color:{VERDE}}}
[class*="st-key-hbdj_imp_"] button{{border-left-color:{ROJO}}}
[class*="st-key-hbdj_adi_"] button{{border-left-color:{AMBAR}}}
[class*="st-key-hbdj_dec_"] button{{border-left-color:{INDIGO}}}
[class*="st-key-hbdj_"][class*="_sel_"] button{{background:#E6F1FC;border-top-color:#BFD8F0;border-right-color:#BFD8F0;border-bottom-color:#BFD8F0}}
[class*="st-key-hist_bdj_ficha"] .hi-frot,[class*="st-key-hist_bdj_ficha"] .hi-fbl,[class*="st-key-hist_bdj_ficha"] .hi-fsub,
[class*="st-key-hist_bdj_ficha"] .hi-datos>div{{text-align:center}}
[class*="st-key-hist_bdj_lista"] [data-testid="stWidgetLabel"]{{justify-content:center;width:100%}}
.st-key-hist_liq_ver,.st-key-hist_liq_ver [data-testid="stRadio"]{{width:100% !important;align-items:center}}
.st-key-hist_liq_ver [role="radiogroup"]{{justify-content:center;width:100%}}
[class*="st-key-hist_bdj_lista"] input{{text-align:center}}
[class*="st-key-hist_liq_abrir"] button[kind="primary"]{{background:{VERDE} !important;border-color:{VERDE} !important}}
.hi-fbl{{font-size:1.75rem;font-weight:800;color:#111827;overflow-wrap:anywhere;line-height:1.25}}
.hi-frot{{font-size:.72rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#6B7280}}
.hi-fsub{{margin-top:4px;color:#1E293B}}
.hi-pasos{{display:flex;margin:22px 0}}
.hi-pasos>div{{flex:1;min-width:0;position:relative;display:flex;flex-direction:column;align-items:center;font-size:.8rem}}
.hi-pasos>div+div::before{{content:"";position:absolute;top:17px;right:50%;width:100%;height:3px;background:#D1D5DB}}
.hi-pasos>div.ok+div.ok::before{{background:#86C7A4}}
.hi-pasos i{{position:relative;z-index:1;width:36px;height:36px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  font-style:normal;font-weight:800;color:#fff;background:{VERDE};margin-bottom:6px}}
.hi-pasos .falta i{{background:{ROJO}}}
.hi-pasos .no i{{background:#fff;border:2px dashed #CBD5E1}}
.hi-pasos small{{color:#6B7280;text-align:center}}
.hi-datos{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:8px}}
.hi-datos>div{{border:1px solid #E5E7EB;border-radius:12px;padding:10px;min-height:66px}}
.hi-datos b{{display:block;font-size:1.15rem;color:#111827}}
@media (max-width:640px){{
  [class*="st-key-hist_bdj_cuerpo"] [data-testid="stHorizontalBlock"]:has([class*="st-key-hist_bdj_lista"]){{flex-direction:column-reverse}}
  [class*="st-key-hist_bdj_cuerpo"] [data-testid="stColumn"]:has([class*="st-key-hist_bdj_"]){{min-width:100% !important}}
  .hi-pasos{{font-size:.7rem}}
  .hi-pasos>div{{font-size:.66rem}}
  .hi-datos{{grid-template-columns:1fr}}
  .hi-enc,.hi-fila{{grid-template-columns:minmax(0,1.2fr) minmax(0,1.3fr) minmax(0,1.1fr)}}
  .hi-enc>:nth-child(1),.hi-enc>:nth-child(4),.hi-enc>:nth-child(5),.hi-enc>:nth-child(6),
  .hi-fila>:nth-child(1),.hi-fila>:nth-child(4),.hi-fila>:nth-child(5),.hi-fila>:nth-child(6){{display:none}}
  .hi-badge{{white-space:normal}}
  .hi-enc{{font-size:.62rem;letter-spacing:0;padding-left:10px}}
  [class*="st-key-hrow"] [data-testid="stColumn"]:last-child{{flex:0 0 7.6rem;min-width:7.6rem}}
  [class*="st-key-hbliq"] button{{width:2.6rem}}
  [class*="st-key-hbliq"] button p{{font-size:0}}
  [class*="st-key-hbliq"] button p span{{font-size:1.05rem}}
  .hi-enc.admin{{padding-right:calc(18px + 7.6rem)}}
  .hi-enc.admin::after{{width:7.6rem}}
}}
</style>"""


def texto(valor) -> str:
    """Texto escapado; vacío si la celda no trae nada (nunca «—» ni «sin dato»)."""
    if valor is None or (not isinstance(valor, str) and pd.isna(valor)):
        return ""
    t = str(valor).strip()
    return "" if t.lower() in ("nan", "none") else html.escape(t)


def dias(valor):
    """int o None."""
    try:
        if valor is None or pd.isna(valor):
            return None
        return int(valor)
    except (TypeError, ValueError):
        return None


def promedio(serie) -> tuple:
    """(texto, n): promedio de días con un decimal si hace falta («14 d», «2.4 d»); «—» sin datos."""
    valores = [d for d in (dias(v) for v in serie) if d is not None]
    if not valores:
        return "—", 0
    m = round(sum(valores) / len(valores), 1)
    return (f"{m:.0f} d" if m == int(m) else f"{m:.1f} d"), len(valores)


def fecha(f) -> str:
    return f"{f:%d/%m/%Y}" if f is not None and not pd.isna(f) else ""


def _spark(serie, ayuda: str) -> str:
    """Línea de tendencia (SVG). Con menos de dos puntos no se dibuja nada."""
    v = [float(x) for x in serie if x is not None]
    if len(v) < 2 or not any(v):
        return ""
    bajo, alto = min(v), max(v)
    rango = (alto - bajo) or 1
    puntos = " ".join(f"{2 + i * 100 / (len(v) - 1):.1f},{(13 if alto == bajo else 23 - (x - bajo) / rango * 20):.1f}"
                      for i, x in enumerate(v))
    return (f'<svg class="hi-spark" viewBox="0 0 104 26" role="img" aria-label="{html.escape(ayuda)}">'
            f'<title>{html.escape(ayuda)}</title><polyline points="{puntos}" fill="none" stroke="#fff" '
            f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/></svg>')


def html_kpi(rotulo: str, valor, color: str, serie=(), ayuda: str = "") -> str:
    """Tarjeta KPI centrada de color sólido, con la tendencia mensual debajo del número."""
    return (f'<div class="kpi-card" style="background:{color};"><div class="kpi-label">{html.escape(rotulo)}</div>'
            f'<div class="kpi-value">{valor}</div>{_spark(serie, ayuda)}</div>')


def series_por_mes(df_anio: pd.DataFrame, liquidado) -> dict:
    """Series del año para las tendencias de las tarjetas, por MES DE RECIBIDO, del primero al último
    con datos. `liquidado`: serie bool alineada con df_anio (estado de hoy, no el que había en el mes).
    Los promedios saltan los meses sin ningún dato."""
    claves = ("recibidos", "sin", "liquidados", "puerto_almacen", "llegada_declaracion")
    series = {k: [] for k in claves}
    if df_anio.empty:
        return series
    for m in range(int(df_anio["Mes"].min()), int(df_anio["Mes"].max()) + 1):
        del_mes = df_anio["Mes"] == m
        series["recibidos"].append(int(del_mes.sum()))
        series["sin"].append(int((del_mes & ~liquidado).sum()))
        series["liquidados"].append(int((del_mes & liquidado).sum()))
        for clave, columna in (("puerto_almacen", "CicloPuertoAlmacen"), ("llegada_declaracion", "CicloLlegadaDeclaracion")):
            valores = [d for d in (dias(v) for v in df_anio.loc[del_mes, columna]) if d is not None]
            series[clave].append(sum(valores) / len(valores) if valores else None)
    return series


def html_kpis(tarjetas: list) -> str:
    """tarjetas: HTML de html_kpi, en el orden en que se muestran."""
    return '<div class="hi-kpis">' + "".join(tarjetas) + "</div>"


def html_meses(conteo: dict, anio: int, mes_activo: int) -> str:
    """Curva de recibidos por mes, del primer al último mes con datos del año.
    conteo: {mes: n}. El mes del periodo elegido va relleno en turquesa."""
    titulo = f'<div class="hi-bx"><h4>Recibidos por mes · {anio}</h4>'
    meses = sorted(m for m, n in conteo.items() if n)
    if not meses:
        return titulo + f'<p class="hi-vacio">Sin recibidos en {anio}.</p></div>'
    rango = range(meses[0], meses[-1] + 1)
    tope = max(conteo.values()) or 1
    puntos, columnas = [], []
    for i, m in enumerate(rango):
        n = int(conteo.get(m, 0))
        y = round(24 + (1 - n / tope) * 114)
        puntos.append(((i + .5) * 100 / len(rango), y))
        columnas.append(f'<div class="hi-mes"><b style="top:{y - 24}px">{n}</b><i class="{"act" if m == mes_activo else ""}" '
                        f'style="top:{y}px"></i><span>{MESES_ES_CORTO[m].capitalize()}</span></div>')
    linea = "M" + " L".join(f"{x:.2f} {y}" for x, y in puntos)
    area = f"{linea} L{puntos[-1][0]:.2f} 148 L{puntos[0][0]:.2f} 148 Z"
    svg = (f'<svg viewBox="0 0 100 150" preserveAspectRatio="none" aria-hidden="true">'
           f'<path d="{area}" fill="{AZUL}" fill-opacity=".13"/><path d="{linea}" fill="none" stroke="{AZUL}" '
           f'stroke-width="3" vector-effect="non-scaling-stroke"/></svg>')
    return titulo + f'<div class="hi-area">{svg}<div class="hi-meses">{"".join(columnas)}</div></div></div>'


def html_paises(paises) -> str:
    """Dona por país. Más de 8 países: los menores se suman en «Otros» para que la dona cuadre."""
    titulo = '<div class="hi-bx"><h4>Por país de origen</h4>'
    serie = pd.Series(list(paises), dtype=object).astype(str).str.strip().replace("", NO_ESPECIFICADO).value_counts()
    if serie.empty:
        return titulo + '<p class="hi-vacio">Sin embarques en el periodo.</p></div>'
    partes = [(str(p), int(n)) for p, n in serie.items()]
    if len(partes) > 8:
        partes = partes[:7] + [("Otros", sum(n for _, n in partes[7:]))]
    total = sum(n for _, n in partes)
    tramos, leyenda, desde = [], [], 0
    for i, (pais, n) in enumerate(partes):
        color = PALETA_PAISES[i % len(PALETA_PAISES)]
        hasta = desde + n
        tramos.append(f"{color} {desde / total * 100:.2f}% {hasta / total * 100:.2f}%")
        leyenda.append(f'<span><i style="background:{color}"></i>{html.escape(pais)} <b>{n}</b></span>')
        desde = hasta
    return (titulo + f'<div class="hi-dona-caja"><div class="hi-dona" style="background:conic-gradient({",".join(tramos)})">'
            f'<span>{total}</span></div><div class="hi-leg">{"".join(leyenda)}</div></div></div>')


def html_graficos(meses: str, paises: str) -> str:
    return f'<div class="hi-graf">{meses}{paises}</div>'


def html_encabezado(rotulo_dias: str, admin: bool) -> str:
    celdas = ("Empresa", "BL", "Descripción", "Origen", "Recibido", rotulo_dias, "Estado")
    return (f'<div class="hi-enc{" admin" if admin else ""}">'
            + "".join(f"<span>{html.escape(c)}</span>" for c in celdas) + "</div>")


_CLASE_EMPRESA = {EMPRESA_ANTILLANA: "emp-ant", EMPRESA_TECNICARIBE: "emp-tec", EMPRESA_MOTOR_IBERICO: "emp-mot"}


def html_empresa(empresa: str) -> str:
    clase = _CLASE_EMPRESA.get(empresa)
    return f'<span class="emp {clase}">{html.escape(empresa)}</span>' if clase else ""


def html_estado(fecha_liq) -> str:
    if fecha_liq is not None:
        return f'<span class="hi-badge" style="background:{VERDE}">Liquidado {fecha_liq:%d/%m}</span>'
    return f'<span class="hi-badge" style="background:{ROJO}">Sin liquidar</span>'


def html_fila(fila: dict, empresa: str, fecha_recibido, fecha_liq, dias_col) -> str:
    d = dias(dias_col)
    borde = VERDE if fecha_liq is not None else ROJO
    celdas = (f"<span>{html_empresa(empresa)}</span>",
              f'<span class="bl">{texto(fila.get(COL_BL))}</span>',
              f"<span>{texto(fila.get(COL_DESC))}</span>",
              f"<span>{texto(fila.get(COL_PAIS))}</span>",
              f"<span>{fecha(fecha_recibido)}</span>",
              f"<strong>{f'{d} d' if d is not None else ''}</strong>",
              f"<span>{html_estado(fecha_liq)}</span>")
    return f'<div class="hi-fila" style="--b:{borde}">' + "".join(celdas) + "</div>"


def html_cotejo(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "") -> str:
    """Cotejo previo a liquidar: cada paso con su estado (verde = cumplido, rojo = pendiente,
    gris = sin dato o no aplica). Lo que no se llenó queda en gris y sin texto inventado."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    pasos = [("Llegada", "ok" if llegada else "no", fecha(llegada) if llegada else ""),
             ("Declaración", "ok" if declaracion else "no", fecha(declaracion) if declaracion else "")]
    if cargo.get("ep"):
        pasos.append(("Impuestos", "ok", "Entrega provisional"))
    elif cargo.get("impuestos") is None:
        pasos.append(("Impuestos", "no", ""))
    else:
        pasos.append(("Impuestos", "ok" if cargo["impuestos"] else "falta", "Pagado" if cargo["impuestos"] else "Pendiente"))
    for concepto, pagado in cargo.get("adicionales") or []:
        pasos.append((str(concepto), "ok" if pagado else "falta", "Pagado" if pagado else "Pendiente"))
    if almacen:
        pasos.append(("Almacén", "ok", fecha(almacen)))
    elif str(tipo_recepcion or "").strip() in ("Venta CIF", "Enviado al Cliente"):
        pasos.append(("Almacén", "no", "No entra"))
    else:
        pasos.append(("Almacén", "no", ""))
    return '<div class="hi-cot">' + "".join(
        f'<span class="{est}">{html.escape(n)}' + (f' <b>{html.escape(v)}</b>' if v else "") + "</span>"
        for n, est, v in pasos) + "</div>"


# v5.62 — bandeja de Liquidación
def estado_bandeja(llegada, declaracion, almacen, cargo, es_cif: bool) -> tuple:
    """(código, texto) del PRIMER paso que falta. Códigos: ok, imp, adi, dec, sin (falta una fecha
    de llegada o de almacén, o los impuestos no tienen dato)."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    if not llegada:
        return "sin", "Sin fecha de llegada"
    if not declaracion:
        return "dec", "Falta declaración"
    if not cargo.get("ep"):
        if cargo.get("impuestos") is None:
            return "sin", "Impuestos sin dato"
        if not cargo["impuestos"]:
            return "imp", "Falta impuestos"
    if any(not pagado for _, pagado in cargo.get("adicionales", [])):
        return "adi", "Falta adicionales"
    if not almacen and not es_cif:
        return "sin", "Sin fecha de almacén"
    return "ok", "Pasos completos"


def html_ficha(bl: str, empresa: str, detalle: str, pasos: list, datos: list) -> str:
    """pasos: [(nombre, "ok" | "falta" | "no", valor)]; datos: [(rótulo, valor)]. Todo se escapa aquí."""
    ruta = "".join(f'<div class="{est}"><i>{"✓" if est == "ok" else "!" if est == "falta" else ""}</i><b>{html.escape(n)}</b>'
                   f'<small>{html.escape(v)}</small></div>' for n, est, v in pasos)
    cajas = "".join(f'<div><span class="hi-frot">{html.escape(r)}</span><b>{texto(v)}</b></div>' for r, v in datos)
    return (f'<div class="hi-frot">BL seleccionado</div><div class="hi-fbl">{texto(bl) or "(sin BL)"}</div>'
            f'<div class="hi-fsub">{html_empresa(empresa)} {texto(detalle)}</div>'
            f'<div class="hi-pasos">{ruta}</div><div class="hi-datos">{cajas}</div>')


def pasos_ficha(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "") -> list:
    """Los cinco pasos de la ficha, con las mismas reglas que la ruta y el cotejo."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    de_fecha = lambda f: ("ok", fecha(f)) if f else ("no", "")   # noqa: E731
    if cargo.get("ep"):
        imp = ("ok", "Entrega Provisional")
    elif cargo.get("impuestos") is None:
        imp = ("no", "Sin dato")
    else:
        imp = ("ok", "Pagado") if cargo["impuestos"] else ("falta", "Pendiente")
    adi = cargo.get("adicionales", [])
    pagados = sum(1 for _, p in adi if p)
    paso_adi = ("ok" if pagados == len(adi) else "falta", f"{pagados} de {len(adi)}" if adi else "")
    tipo = str(tipo_recepcion or "").strip()
    paso_alm = de_fecha(almacen) if almacen or not tipo else ("ok", tipo)
    return [("Llegada", *de_fecha(llegada)), ("Declaración", *de_fecha(declaracion)), ("Impuestos", *imp),
            ("Adicionales", *paso_adi), ("Almacén", *paso_alm)]
