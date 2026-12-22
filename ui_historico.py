"""
ui_historico.py — HTML del Histórico de Cargas y de su lista de Liquidación (v6.0).

Solo arma texto HTML; no lee ni escribe el Sheet. La tabla, los contenedores y la curva salen de
ui_tablero y la ruta de pasos de trazabilidad: es el mismo lenguaje de Tránsito y Puerto.
Un dato que no se llenó en Tránsito queda vacío (nunca «sin dato»).
"""

from __future__ import annotations

import html

import pandas as pd

import trazabilidad as tz
import ui_tablero as tb
from logica import EMPRESA_SIN_ASIGNAR, texto_dias
from sheets_io import COL_BL, COL_CANT, COL_CLIENTE_STOCK, COL_DESC, COL_MODELO, COL_PAIS, formato_eta

CSS = """<style>
.hi-cot{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;margin:.35rem 0 .6rem}
.hi-cot span{display:inline-flex;gap:6px;align-items:baseline;padding:4px 12px;border-radius:999px;font-size:.94rem;
  background:#F1F5F9;color:#5B6675}
.hi-cot span b{font-weight:600}
.hi-cot .ok{background:#E4F3EA;color:#1F7A4D}
.hi-cot .falta{background:#FBE4E7;color:#B4233A}
[class*="st-key-hfranja"]{border-radius:12px;padding:1rem 1.1rem;background:#F8FAFD;border:1px solid #E2E8F0;max-width:58rem;margin:.2rem auto 0}
[class*="st-key-hfranja"] [data-testid="stMarkdownContainer"] p,[class*="st-key-hfranja"] [data-testid="stCaptionContainer"]{text-align:center}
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


# v6.0 — filas de la tabla
def _pasos(fila: dict, cargo, fechas: tuple, fecha_liq) -> tuple:
    tipo = str(fila.get("Tipo_Recepcion", "") or "").strip()
    return (*fechas, cargo, tipo, fecha_liq)


def _detalle(fila: dict, pasos: tuple, extra: list) -> str:
    """La fila abierta: la ruta completa y lo que no cabe en la tabla."""
    modelo, cliente, cantidad = (texto_plano(fila.get(c)) for c in (COL_MODELO, COL_CLIENTE_STOCK, COL_CANT))
    datos = extra + [("Modelo o serie", modelo), ("Cliente", cliente), ("Cantidad", cantidad)]
    return (f'<div class="tb-det">{tz.html_cinta(*pasos)}<div style="height:.9rem"></div>{tb.datos_fila(datos)}</div>')


def texto_plano(valor) -> str:
    """Como texto(), pero sin escapar: para lo que escapa quien lo dibuja."""
    return html.unescape(texto(valor))


def html_fila_recibido(fila: dict, empresa: str, fecha_recibido, fecha_liq, dias_col, cargo, fechas: tuple,
                       abierta: bool = False) -> str:
    """Una fila de Almacén, Venta CIF o Enviado al cliente. fechas = (llegada, declaración, almacén)."""
    d = dias(dias_col)
    empresa = "" if empresa == EMPRESA_SIN_ASIGNAR else empresa
    bl, desc, pais = texto(fila.get(COL_BL)), texto(fila.get(COL_DESC)), texto(fila.get(COL_PAIS))
    recibido = html.escape(formato_eta(fecha_recibido)) if fecha_recibido is not None else ""
    cuanto = f'<b class="tb-n">{d}</b> <span class="tb-gris">{"día" if d == 1 else "días"}</span>' if d is not None else ""
    if fecha_liq is not None:
        estado = f'<span class="tb-verde">Liquidado</span><small>{html.escape(formato_eta(fecha_liq))}</small>'
        corto = f'<span class="tb-verde">Liquidado {fecha_liq:%d/%m}</span>'
    else:
        estado = corto = '<span class="tb-rojo">Sin liquidar</span>'
    celdas = [html.escape(empresa), f'<b class="tb-n">{bl}</b>', f"<b>{desc}</b>", pais, (recibido, "tb-n"), cuanto, estado]
    movil = [(f'<b class="tb-n">{bl}</b>', corto), (f"<b>{desc}</b>", ""),
             (f'<span class="tb-gris">{html.escape(empresa)}</span>', f'<span class="tb-gris">{pais}</span>'),
             (f'<span class="tb-gris">{f"Recibido {recibido}" if recibido else ""}</span>', cuanto)]
    return tb.html_fila("tb-gH", celdas, movil,
                        _detalle(fila, _pasos(fila, cargo, fechas, fecha_liq),
                                 [("Categoría", texto_plano(fila.get("Categoria_Origen")))]), abierta)


COLOR_FALTA = {"ok": "tb-verde", "imp": "tb-rojo", "adi": "", "dec": "tb-ambar", "sin": "tb-gris"}


def html_fila_liquidacion(fila: dict, empresa: str, espera: int, fecha_liq, estado: tuple, cargo, fechas: tuple,
                          abierta: bool = False) -> str:
    """Una fila de la lista Liquidación. estado = (código, texto) de estado_bandeja."""
    empresa = "" if empresa == EMPRESA_SIN_ASIGNAR else empresa
    bl, desc, categoria = texto(fila.get(COL_BL)), texto(fila.get(COL_DESC)), texto(fila.get("Categoria_Origen"))
    pasos = _pasos(fila, cargo, fechas, fecha_liq)
    if fecha_liq is not None:
        cuanto, falta = "", f'<span class="tb-verde">Liquidado</span><small>{html.escape(formato_eta(fecha_liq))}</small>'
    else:
        cuanto = f'<b class="tb-n">{espera}</b> <span class="tb-gris">{"día" if espera == 1 else "días"}</span>'
        rotulo = "Listo para liquidar" if estado[0] == "ok" else estado[1]
        falta = f'<span class="{COLOR_FALTA.get(estado[0], "")}">{html.escape(rotulo)}</span>'
    celdas = [f'<b class="tb-n">{bl or "(sin BL)"}</b>', f"<b>{desc}</b><small>{html.escape(empresa)}</small>", categoria,
              (cuanto, "tb-dias"), tz.html_mini(tz.pasos_ruta(*pasos)), falta]
    movil = [(f'<b class="tb-n">{bl or "(sin BL)"}</b>', cuanto), (f"<b>{desc}</b>", ""),
             (f'<span class="tb-gris">{categoria}</span>', falta)]
    ciclo = dias(fila.get("CicloPuertoAlmacen"))
    return tb.html_fila("tb-gL", celdas, movil,
                        _detalle(fila, pasos, [("Empresa", empresa, True), ("Origen", texto_plano(fila.get(COL_PAIS))),
                                               ("Puerto a almacén", texto_dias(ciclo) if ciclo is not None else "")]), abierta)
