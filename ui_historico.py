"""
ui_historico.py — HTML del Histórico de Cargas (v5.59, opción 10 de la ronda 5 de maquetas).

Solo arma texto HTML/CSS; no lee ni escribe el Sheet. Mismo lenguaje visual que Tránsito:
encabezado con los logos (ui_encabezado), selector con el degradado azul → turquesa de las
categorías, tarjetas KPI de color sólido (tarjeta_kpi), barras por país con PALETA_PAISES y la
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
DEGRADADO = f"linear-gradient(90deg,{AZUL},{TURQUESA})"
ANCHO_ACCIONES = "7.6rem"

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
.hi-bx{{background:#fff;border:1px solid #E5E7EB;border-radius:14px;padding:16px 18px;box-shadow:0 1px 3px rgba(17,24,39,.06)}}
.hi-bx h4{{margin:0 0 10px;padding:0;font-size:.75rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#6B7280}}
.hi-meses{{display:flex;gap:6px;align-items:flex-end;height:180px;border-bottom:1px solid #E5E7EB}}
.hi-mes{{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:4px;height:100%}}
.hi-mes b{{font-size:.75rem;color:#374151}} .hi-mes i{{width:70%;border-radius:6px 6px 0 0;display:block}}
.hi-mes span{{font-size:.75rem;color:#6B7280}}
.hi-pf{{display:grid;grid-template-columns:minmax(72px,34%) 1fr 30px;align-items:center;gap:8px;padding:4px 0;font-size:.85rem;color:#374151}}
.hi-pb{{background:rgba(0,0,0,.06);border-radius:6px;height:14px;overflow:hidden}} .hi-pb i{{display:block;height:100%;border-radius:6px}}
.hi-pf b{{text-align:right}}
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
[class*="st-key-hbliq_on"] button{{background:#E8F5E9 !important;color:{VERDE} !important;border-color:#A5D6A7 !important}}
.hi-enc,.hi-fila{{display:grid;grid-template-columns:{COLUMNAS};gap:10px;align-items:center;text-align:center}}
.hi-enc{{background:{DEGRADADO};color:#fff;font-size:.69rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;
  padding:12px 18px}}
.hi-enc.admin{{padding-right:calc(18px + {ANCHO_ACCIONES})}}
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
@media (max-width:640px){{
  .hi-enc,.hi-fila{{grid-template-columns:minmax(0,1.2fr) minmax(0,1.3fr) minmax(0,1.1fr)}}
  .hi-enc>:nth-child(1),.hi-enc>:nth-child(4),.hi-enc>:nth-child(5),.hi-enc>:nth-child(6),
  .hi-fila>:nth-child(1),.hi-fila>:nth-child(4),.hi-fila>:nth-child(5),.hi-fila>:nth-child(6){{display:none}}
  .hi-badge{{white-space:normal}}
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


def html_kpis(tarjetas: list) -> str:
    """tarjetas: HTML de ui_componentes.tarjeta_kpi, en el orden en que se muestran."""
    return '<div class="hi-kpis">' + "".join(tarjetas) + "</div>"


def html_meses(conteo: dict, anio: int, mes_activo: int) -> str:
    """Barras de recibidos por mes, del primer al último mes con datos del año.
    conteo: {mes: n}. El mes del periodo elegido va en turquesa."""
    meses = sorted(m for m, n in conteo.items() if n)
    if not meses:
        return f'<div class="hi-bx"><h4>Recibidos por mes · {anio}</h4><p class="hi-vacio">Sin recibidos en {anio}.</p></div>'
    tope = max(conteo.values()) or 1
    barras = []
    for m in range(meses[0], meses[-1] + 1):
        n = int(conteo.get(m, 0))
        color = TURQUESA if m == mes_activo else AZUL
        barras.append(f'<div class="hi-mes"><b>{n}</b><i style="height:{round(n / tope * 140)}px;background:{color}"></i>'
                      f'<span>{MESES_ES_CORTO[m].capitalize()}</span></div>')
    return f'<div class="hi-bx"><h4>Recibidos por mes · {anio}</h4><div class="hi-meses">{"".join(barras)}</div></div>'


def html_paises(paises) -> str:
    serie = pd.Series(list(paises), dtype=object).astype(str).str.strip().replace("", NO_ESPECIFICADO).value_counts()
    if serie.empty:
        return '<div class="hi-bx"><h4>Por país de origen</h4><p class="hi-vacio">Sin embarques en el periodo.</p></div>'
    tope = int(serie.max()) or 1
    filas = []
    for i, (pais, n) in enumerate(serie.head(8).items()):
        filas.append(f'<div class="hi-pf"><span>{html.escape(str(pais))}</span><span class="hi-pb">'
                     f'<i style="width:{max(4.0, int(n) / tope * 100):.1f}%;background:{PALETA_PAISES[i % len(PALETA_PAISES)]}"></i>'
                     f'</span><b>{int(n)}</b></div>')
    return f'<div class="hi-bx"><h4>Por país de origen</h4>{"".join(filas)}</div>'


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
