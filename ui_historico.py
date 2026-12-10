"""
ui_historico.py — HTML del Histórico (v5.58): indicadores, tabla y fila abierta con el trayecto.

Solo arma texto HTML/CSS; no lee ni escribe el Sheet y no usa Streamlit. Los colores son los de
Tránsito (azul #2E86DE → turquesa #17A2B8, verde de Recibido, rojo de Retrasado, índigo).
Regla de la fila abierta: un dato que no se llenó en Tránsito no se muestra (no hay «sin dato»);
Cliente / Stock no se muestra nunca.
"""

from __future__ import annotations

import html

import pandas as pd

from logica import es_aereo
from sheets_io import COL_BL, COL_CANT, COL_DESC, COL_MODELO, COL_PAIS, COL_VIA

AZUL, TURQUESA, INDIGO, VERDE, ROJO = "#2E86DE", "#17A2B8", "#5C6BC0", "#2E7D32", "#D7263D"
DEGRADADO = f"linear-gradient(90deg,{AZUL},{TURQUESA})"
DESTINO = "Rep. Dominicana"

# Columnas de la tabla: BL, Mercancía, Origen, Categoría, Recibido, Liquidación, días.
COLUMNAS = "minmax(0,1.3fr) minmax(0,1.6fr) minmax(0,.8fr) minmax(0,1fr) minmax(0,.8fr) minmax(0,1.3fr) minmax(0,.9fr)"

CSS = f"""<style>
.hi-titulo{{text-align:center;margin:.2rem 0 1rem}}
.hi-titulo h2{{margin:0;padding:0;font-size:2rem;font-weight:800;color:#1F6DB8;
  background:{DEGRADADO};-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}}
.hi-titulo p{{margin:.2rem 0 0;color:#4B6584}}
[class*="st-key-hfiltros"]{{background:#fff;border:1px solid #DCE7F3;border-radius:18px;padding:1rem 1.2rem;
  box-shadow:0 1px 3px rgba(46,134,222,.08)}}
[class*="st-key-hfiltros"] label p{{color:#1F6DB8;font-weight:700;font-size:.78rem;text-transform:uppercase;
  letter-spacing:.05em;text-align:center;width:100%}}
[class*="st-key-hfiltros"] label{{justify-content:center;width:100%}}
[class*="st-key-hfiltros"] input{{text-align:center}}
[class*="st-key-hdescarga"]{{align-items:center}}
.hi-kpis{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:.4rem 0 1rem}}
.hi-kpi{{position:relative;overflow:hidden;background:#fff;border:1px solid #DCE7F3;border-radius:18px;
  padding:18px 12px 14px;text-align:center;box-shadow:0 1px 3px rgba(46,134,222,.08)}}
.hi-kpi::before{{content:"";position:absolute;left:0;right:0;top:0;height:5px;background:var(--c)}}
.hi-kpi .ic{{width:38px;height:38px;border-radius:50%;margin:0 auto 6px;display:flex;align-items:center;
  justify-content:center;background:var(--t);color:var(--c)}}
.hi-kpi .lb{{font-size:.74rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#4B6584}}
.hi-kpi .v{{font-size:2rem;font-weight:800;color:var(--c);line-height:1.15}}
.hi-kpi .n{{font-size:.75rem;color:#6B7280}}
@media (max-width:900px){{.hi-kpis{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
[class*="st-key-htabla"]{{background:#fff;border:1px solid #DCE7F3;border-radius:18px;padding-bottom:.3rem;
  box-shadow:0 1px 3px rgba(46,134,222,.08)}}
[class*="st-key-htabla"] [data-testid="stElementContainer"]{{margin-bottom:0}}
[class*="st-key-htabla"] [data-testid="stVerticalBlock"]{{gap:0}}
[class*="st-key-hfila"] [data-testid="stHorizontalBlock"]{{gap:0;align-items:center;border-top:1px solid #EEF2F6}}
[class*="st-key-hfila_abierta"] [data-testid="stHorizontalBlock"],[class*="st-key-hfila_abierta"] [data-testid="stColumn"]{{background:#EAF4FD}}
[class*="st-key-hexpb"] button{{width:2rem;height:2rem;min-height:2rem;padding:0;border-radius:50%;
  background:#EAF4FD;color:#1F6DB8;border:1px solid #BFD8F0}}
[class*="st-key-hexpb"] button:hover{{background:{AZUL};color:#fff}}
[class*="st-key-hexpb"] button p{{font-size:.95rem!important;font-weight:800;line-height:1}}
.hi-enc,.hi-fila{{display:grid;grid-template-columns:{COLUMNAS};gap:10px;align-items:center;text-align:center}}
.hi-enc{{border-radius:17px 17px 0 0;background:{DEGRADADO};color:#fff;font-size:.8rem;font-weight:700;text-transform:uppercase;
  letter-spacing:.04em;padding:.75rem 3.2rem .75rem 1rem}}
.hi-fila{{padding:.7rem 0 .7rem 1rem;font-size:.9rem;color:#0F172A}}
.hi-fila.abierta{{box-shadow:inset 4px 0 0 {AZUL}}}
.hi-fila .bl{{font-weight:700;color:#1F6DB8;overflow-wrap:anywhere}}
.hi-chip{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:.75rem;font-weight:700;white-space:nowrap}}
.hi-chip.ok{{background:#E8F5E9;color:{VERDE}}} .hi-chip.no{{background:#FDECEE;color:#C21F34}}
.hi-panel{{display:flex;flex-wrap:wrap;gap:20px;align-items:center;padding:1.2rem 1.4rem;
  background:linear-gradient(180deg,#F3F9FE,#FFFFFF);border-top:1px solid #CFE3F7}}
.hi-mapa{{flex:1.5 1 420px;position:relative;height:220px;border-radius:16px;overflow:hidden;
  background:radial-gradient(circle at 30% 40%,#DCEEFC,#F3F9FE 70%);border:1px solid #DCE7F3}}
.hi-mapa svg{{position:absolute;inset:0;width:100%;height:100%}}
.hi-pto{{position:absolute;display:flex;flex-direction:column;align-items:center;gap:3px;text-align:center;
  transform:translateX(-50%);font-weight:700;color:#0F172A}}
.hi-pto i{{width:16px;height:16px;border-radius:50%;border:4px solid #fff;box-shadow:0 0 0 2px var(--c);background:var(--c)}}
.hi-pto{{white-space:nowrap}} .hi-pto small{{font-size:.75rem;font-weight:500;color:#475569}}
.hi-transito{{position:absolute;left:50%;top:9%;transform:translateX(-50%);background:#fff;border:1px solid #BFD8F0;
  color:#1F6DB8;border-radius:999px;padding:5px 14px;font-weight:800;white-space:nowrap;display:flex;gap:8px;align-items:center}}
.hi-datos{{flex:1 1 300px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;text-align:center}}
.hi-dato{{background:#fff;border:1px solid #DCE7F3;border-top:3px solid var(--c);border-radius:12px;padding:10px 12px}}
.hi-dato.ancho{{grid-column:span 2}}
.hi-dato .lb{{font-size:.72rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#4B6584}}
.hi-dato .v{{font-weight:800;font-size:1.02rem;color:#0F172A;margin-top:2px;overflow-wrap:anywhere}}
.hi-dato .v.mono{{font-family:ui-monospace,Menlo,monospace;font-weight:700;font-size:.95rem}}
[class*="st-key-hacciones"]{{padding:.3rem 1.4rem 1rem;background:#fff}}
[class*="st-key-hfila"] [data-testid="stHorizontalBlock"]{{flex-wrap:nowrap}}
[class*="st-key-hfila"] [data-testid="stColumn"]:first-child{{flex:1 1 auto;min-width:0}}
[class*="st-key-hfila"] [data-testid="stColumn"]:last-child{{flex:0 0 2.8rem;min-width:2.8rem}}
@media (max-width:640px){{
  .hi-enc,.hi-fila{{grid-template-columns:minmax(0,1.2fr) minmax(0,1.3fr) minmax(0,1.2fr)}}
  .hi-enc span:nth-child(3),.hi-enc span:nth-child(4),.hi-enc span:nth-child(5),.hi-enc span:nth-child(7),
  .hi-fila>:nth-child(3),.hi-fila>:nth-child(4),.hi-fila>:nth-child(5),.hi-fila>:nth-child(7){{display:none}}
  .hi-enc{{padding-right:3rem}} .hi-fila{{font-size:.85rem}}
  .hi-chip{{white-space:normal}}
  .hi-pto{{font-size:.85rem}} .hi-transito{{font-size:.85rem}}
}}
</style>"""

_ICONOS = {
    "ok": '<path d="M4 12l5 5L20 6"></path>',
    "no": '<circle cx="12" cy="12" r="9"></circle><path d="M12 7v6M12 16.5v.5"></path>',
    "barco": '<path d="M3 15h18l-2.5 4h-13z"></path><path d="M6 15V9h12v6"></path><path d="M12 9V5"></path>',
    "avion": '<path d="M2 13l20-6-6 14-3-7z"></path>',
    "doc": '<path d="M6 3h9l4 4v14H6z"></path><path d="M9 12h7M9 16h5"></path>',
}


def _svg(nombre: str, t: int = 20) -> str:
    return (f'<svg viewBox="0 0 24 24" width="{t}" height="{t}" fill="none" stroke="currentColor" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'{_ICONOS[nombre]}</svg>')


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


def html_titulo(subtitulo: str) -> str:
    return f'<div class="hi-titulo"><h2>Histórico de embarques recibidos</h2><p>{html.escape(subtitulo)}</p></div>'


def _kpi(color: str, tinte: str, icono: str, rotulo: str, valor, nota: str = "") -> str:
    n = f'<div class="n">{html.escape(nota)}</div>' if nota else ""
    return (f'<div class="hi-kpi" style="--c:{color};--t:{tinte}"><div class="ic">{_svg(icono)}</div>'
            f'<div class="lb">{html.escape(rotulo)}</div><div class="v">{valor}</div>{n}</div>')


def html_kpis(recibidos: int, sin_liquidar: int, pto_alm: tuple, lleg_decl: tuple) -> str:
    """pto_alm y lleg_decl: (texto, n) de `promedio`."""
    def nota(n):
        return f"{n} embarque{'s' if n != 1 else ''} con ambas fechas" if n else ""
    return ('<div class="hi-kpis">'
            + _kpi(VERDE, "#E8F5E9", "ok", "Recibidos", recibidos)
            + _kpi(ROJO, "#FDECEE", "no", "Sin liquidar", sin_liquidar)
            + _kpi(AZUL, "#E6F1FC", "barco", "Puerto → almacén · promedio", pto_alm[0], nota(pto_alm[1]))
            + _kpi(TURQUESA, "#E3F5F8", "doc", "Llegada → declaración · promedio", lleg_decl[0], nota(lleg_decl[1]))
            + "</div>")


def html_encabezado(rotulo_dias: str) -> str:
    celdas = ("BL", "Mercancía", "Origen", "Categoría", "Recibido", "Liquidación", rotulo_dias)
    return '<div class="hi-enc">' + "".join(f"<span>{html.escape(c)}</span>" for c in celdas) + "</div>"


def chip_liquidacion(fecha_liq) -> str:
    if fecha_liq is not None:
        return f'<span class="hi-chip ok">Liquidado {fecha(fecha_liq)}</span>'
    return '<span class="hi-chip no">Sin liquidar</span>'


def html_fila(fila: dict, fecha_recibido, fecha_liq, dias_col, abierta: bool) -> str:
    d = dias(dias_col)
    celdas = (f'<span class="bl">{texto(fila.get(COL_BL))}</span>',
              f'<span>{texto(fila.get(COL_DESC))}</span>',
              f'<span>{texto(fila.get(COL_PAIS))}</span>',
              f'<span>{texto(fila.get("Categoria_Origen"))}</span>',
              f'<span>{fecha(fecha_recibido)}</span>',
              f'<span>{chip_liquidacion(fecha_liq)}</span>',
              f'<strong>{f"{d} d" if d is not None else "—"}</strong>')
    return f'<div class="hi-fila{" abierta" if abierta else ""}">' + "".join(celdas) + "</div>"


def _dato(rotulo: str, valor_html: str, color: str, mono: bool = False, ancho: bool = False) -> str:
    if not valor_html:
        return ""
    return (f'<div class="hi-dato{" ancho" if ancho else ""}" style="--c:{color}"><div class="lb">{rotulo}</div>'
            f'<div class="v{" mono" if mono else ""}">{valor_html}</div></div>')


def html_panel(fila: dict, empresa: str, salida, llegada, declaracion, almacen, fecha_liq) -> str:
    """Fila abierta: trayecto origen → RD y los datos del embarque que sí se llenaron."""
    origen = texto(fila.get(COL_PAIS))
    aereo = es_aereo(fila.get(COL_VIA, ""))
    pildora = ""
    if salida is not None and llegada is not None and llegada >= salida:
        n = (llegada - salida).days
        pildora = (f'<div class="hi-transito">{_svg("avion" if aereo else "barco", 18)} '
                   f'{n} d en tránsito</div>')
    pto_origen = (f'<div class="hi-pto" style="left:12%;top:62%;--c:{AZUL}"><i></i>{origen}'
                  f'{f"<small>salida {fecha(salida)}</small>" if salida is not None else ""}</div>') if origen else ""
    pto_destino = (f'<div class="hi-pto" style="left:80%;top:56%;--c:{VERDE}"><i></i>{DESTINO}'
                   f'{f"<small>llegada {fecha(llegada)}</small>" if llegada is not None else ""}</div>')
    mapa = (f'<div class="hi-mapa"><svg viewBox="0 0 600 220" preserveAspectRatio="none" aria-hidden="true">'
            f'<path d="M75 150 C 200 10, 400 10, 480 130" fill="none" stroke="{AZUL}" stroke-width="3" '
            f'stroke-dasharray="8 7" vector-effect="non-scaling-stroke"></path></svg>'
            f'{pildora}{pto_origen}{pto_destino}</div>')

    cantidad = texto(fila.get(COL_CANT))
    series = "<br>".join(texto(s) for s in str(fila.get(COL_MODELO, "") or "").split("//") if texto(s))
    empresa_html = "" if not empresa or empresa == "Sin empresa" else html.escape(empresa)
    # Con un número impar de datos, la mercancía ocupa todo el ancho para que no quede un hueco.
    n_datos = sum(1 for v in (cantidad, empresa_html, series, fecha(declaracion), fecha(almacen)) if v) + 1
    datos = (_dato("Mercancía", texto(fila.get(COL_DESC)), VERDE, ancho=n_datos % 2 == 1)
             + _dato("Cantidad", cantidad, VERDE)
             + _dato("Empresa", empresa_html, INDIGO)
             + _dato("Modelo / serie", series, AZUL, mono=True)
             + _dato("Declaración", fecha(declaracion), TURQUESA)
             + _dato("Recibido en almacén", fecha(almacen), TURQUESA)
             + _dato("Estatus", chip_liquidacion(fecha_liq), VERDE if fecha_liq is not None else ROJO, ancho=True))
    return f'<div class="hi-panel">{mapa}<div class="hi-datos">{datos}</div></div>'
