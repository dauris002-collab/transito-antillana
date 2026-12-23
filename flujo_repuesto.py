"""
flujo_repuesto.py - Recorrido de una línea de orden de compra, de la colocación a la liquidación.

    Colocada → Salió de fábrica → Consolidador → Embarcada → En puerto → Declaración → Impuestos →
    Adicionales → Almacén → Liquidación

Hasta el BL lo que se sabe está en la línea del Sheet de órdenes. De ahí en adelante sale del BL:
 1. si el BL está en la plataforma de Cargas (categorías o 'Recibido (Mes)', más Pagos y Entrega
    Provisional), se LEE de ahí y nadie lo digita otra vez;
 2. si no está (aéreos que no entran), de la pestaña «Embarques» del Sheet de órdenes.

Solo reglas y HTML: no lee ni escribe ningún Sheet. De sheets_io, logica y trazabilidad usa nombres
que ya existían (CONTEXT.md, 17 nov 2026).
"""

from __future__ import annotations

import re

import pandas as pd

import sheets_io as sio
import trazabilidad as tz
from logica import clave_bl

NOMBRES = ("Colocada", "Salió de fábrica", "Consolidador", "Embarcada", "En puerto", "Declaración", "Impuestos",
           "Adicionales", "Almacén", "Liquidación")
# Cómo se llama una línea que llegó hasta ese paso. Impuestos y Adicionales son pagos: no mueven la mercancía.
ETIQUETAS = ("Colocada", "Salió de fábrica", "En consolidador", "Embarcada", "En puerto", "Declarada", "Declarada",
             "Declarada", "En almacén", "Liquidada")
ICONOS_PASO = ("documento", "camion", "almacen", "barco", "grua", "documento", "aduana", "dinero", "almacen", "listo")
FABRICA, CONSOLIDADOR, EMBARCADA, PUERTO, DECLARADA, ALMACEN, LIQUIDADA = 1, 2, 3, 4, 5, 8, 9


def _hay(d) -> bool:
    return d is not None and not (not isinstance(d, str) and pd.isna(d))


def _dia(d) -> str:
    """'05 dic' para una fecha; un texto («No aplica») se muestra tal cual."""
    if not _hay(d):
        return ""
    return d if isinstance(d, str) else f"{d.day:02d} {tz.MESES[d.month - 1]}"


def _fecha(valor):
    return sio.parsear_fecha(valor) if str(valor if valor is not None else "").strip() else None


# ---------------------------------------------------------------------------
# DE DÓNDE SALE CADA BL
# ---------------------------------------------------------------------------
def _info(origen, salida=None, eta=None, llegada=None, decl=None, imp=("no", ""), adic=("no", ""), alm=None, liq=None):
    return {"origen": origen, "salida": salida, "eta": eta, "llegada": llegada, "decl": decl, "imp": imp,
            "adic": adic, "alm": alm, "liq": liq}


def rango_info(i: dict) -> int:
    """Hasta dónde llegó un BL. Con estar en Cargas o en Embarques ya está embarcado."""
    for clave, rango in (("liq", LIQUIDADA), ("alm", ALMACEN), ("decl", DECLARADA), ("llegada", PUERTO)):
        if _hay(i[clave]):
            return rango
    return EMBARCADA


def _pagos_de(cargo) -> tuple:
    """(impuestos, adicionales) como (estado, texto), con el mismo criterio que la ruta de Cargas."""
    if cargo is None:
        return ("no", ""), ("no", "")
    if cargo.get("ep"):
        imp = ("ok", "Entrega Provisional")
    elif cargo["impuestos"] is None:
        imp = ("no", "")
    else:
        imp = ("ok", "Pagado") if cargo["impuestos"] else ("falta", "Pendiente")
    conceptos = cargo["adicionales"]
    if not conceptos:
        return imp, ("ok", "")
    pagados = sum(1 for _, p in conceptos if p)
    estado = "ok" if pagados == len(conceptos) else "amb" if pagados else "falta"
    return imp, (estado, f"{pagados} de {len(conceptos)}")


def _menor(actual, nuevo):
    """Un BL en dos sitios: manda el más atrasado, para no dar por hecho lo que falta."""
    return nuevo if actual is None or rango_info(nuevo) < rango_info(actual) else actual


def indice_cargas(datos: dict, cargos: dict) -> dict:
    """{clave_bl: info} con los BL de la plataforma de Cargas."""
    indice: dict = {}
    for nombre, recibido in (("activos", False), ("historico", True)):
        df = datos.get(nombre)
        if df is None or df.empty:
            continue
        for f in df.to_dict("records"):
            clave = clave_bl(f.get(sio.COL_BL, ""))
            if not clave:
                continue
            eta = _fecha(f.get(sio.COL_ETA))
            llego = recibido or sio.es_llego_si(f.get(sio.COL_LLEGO, ""))
            llegada = (_fecha(f.get(sio.COL_FECHA_LLEGADA_PUERTO)) or eta) if llego else None
            almacen = None
            if recibido:
                tipo = str(f.get(sio.COL_TIPO_RECEPCION, "") or "").strip()
                almacen = _fecha(f.get(sio.COL_FECHA_ALMACEN)) or (tipo if tipo and tipo != "nan" else None)
            imp, adic = _pagos_de(cargos.get(clave))
            info = _info("cargas", salida=_fecha(f.get(sio.COL_FECHA_SALIDA)), eta=eta, llegada=llegada,
                         decl=_fecha(f.get(sio.COL_FECHA_DECLARACION)), imp=imp, adic=adic, alm=almacen,
                         liq=tz.liquidacion_de(f)[0])
            indice[clave] = _menor(indice.get(clave), info)
    return indice


def indice_embarques(registros: list) -> dict:
    """{clave_bl: info} con las filas de la pestaña «Embarques» (crudas, ya por clave interna)."""
    indice: dict = {}
    for r in registros:
        clave = clave_bl(r.get("bl", ""))
        if not clave:
            continue
        texto = str(r.get("decl", "") or "").strip()
        decl = r.get("f_decl") or (texto if clave_bl(texto) in ("no aplica", "n/a", "na") else None)
        imp = ("ok", "Pagado") if r.get("f_imp") else ("no", "")
        adic = ("ok", "Pagado") if r.get("f_adic") else ("no", "")
        info = _info("embarques", llegada=r.get("f_llegada"), decl="No aplica" if isinstance(decl, str) else decl,
                     imp=imp, adic=adic, alm=r.get("f_alm"), liq=r.get("f_liq"))
        indice[clave] = _menor(indice.get(clave), info)
    return indice


def partir_bl(texto: str) -> list:
    return [p.strip() for p in re.split(r"\s+/\s+|;|,", texto or "") if p.strip()]


def info_de(texto_bl: str, cargas: dict, embarques: dict) -> tuple:
    """(info | None, [BL que no están en ningún sitio]). Cargas manda sobre Embarques. Con varios BL en la
    celda (envío partido) manda el más atrasado."""
    if not (texto_bl or "").strip():
        return None, []
    partes = [texto_bl] if clave_bl(texto_bl) in cargas or clave_bl(texto_bl) in embarques else partir_bl(texto_bl)
    info, perdidos = None, []
    for p in partes:
        clave = clave_bl(p)
        hallado = cargas.get(clave) or embarques.get(clave)
        if hallado is None:
            perdidos.append(p)
        else:
            info = _menor(info, hallado)
    return info, perdidos


# ---------------------------------------------------------------------------
# UNA LÍNEA
# ---------------------------------------------------------------------------
def rango_linea(ln: dict, info) -> int:
    """El paso más avanzado del que hay constancia: una fecha, lo despachado, el estatus escrito o el BL."""
    est = ln.get("estatus") or ""
    pruebas = [0]
    if ln.get("salfab") or (ln.get("desp") or 0) > 0 or est == "DESPACHADO":
        pruebas.append(FABRICA)
    if ln.get("consol"):
        pruebas.append(CONSOLIDADOR)
    if ln.get("embarque") or est == "EN TRÁNSITO":
        pruebas.append(EMBARCADA)
    if est == "EN PUERTO":
        pruebas.append(PUERTO)
    if info:
        pruebas.append(rango_info(info))
    return max(pruebas)


def pasos_linea(ln: dict, info) -> list:
    """[(nombre, texto, estado, ícono)] de los diez pasos, para `trazabilidad.html_ruta_libre`."""
    rango = rango_linea(ln, info)
    i = info or _info("")
    fechas = (ln.get("fdoc"), ln.get("salfab"), ln.get("consol"), ln.get("embarque") or i["salida"], i["llegada"])
    pasos = []
    for n in range(PUERTO + 1):
        texto = _dia(fechas[n])
        if n == PUERTO and not texto:
            eta = i["eta"] or ln.get("eta")
            texto = f"ETA {_dia(eta)}" if _hay(eta) else ""
        pasos.append((texto, "ok" if n <= rango else "no"))
    pasos.append((_dia(i["decl"]), "ok" if _hay(i["decl"]) else "no"))
    for estado, texto in (i["imp"], i["adic"]):
        pasos.append((texto, estado))
    for clave in ("alm", "liq"):
        pasos.append((_dia(i[clave]), "ok" if _hay(i[clave]) else "no"))
    return [(NOMBRES[n], texto, estado, ICONOS_PASO[n]) for n, (texto, estado) in enumerate(pasos)]


def pago_pendiente(info) -> str:
    """Lo que falta pagar de un BL que ya está en puerto; "" si nada o si todavía no llegó."""
    if not info or rango_info(info) < PUERTO:
        return ""
    faltan = [n for n, (estado, _) in (("impuestos", info["imp"]), ("adicionales", info["adic"]))
              if estado in ("falta", "amb")]
    return "Faltan " + " y ".join(faltan) if faltan else ""


_COLOR = {"ok": ("#3E9A68", "#3E9A68"), "med": ("#fff", "#3E9A68"), "falta": ("#fff", "#C22A40"), "amb": ("#fff", "#D9A521")}


def mini(estados: list) -> str:
    """La ruta en pequeño: un punto por paso. `estados` = [(nombre, texto, estado, …)]."""
    x, y = [8 + 20 * i for i in range(len(estados))], [24, 10] * 5
    lineas = "".join(f'<path d="M{x[i - 1]},{y[i - 1]} C{x[i - 1] + 10},{y[i - 1]} {x[i] - 10},{y[i]} {x[i]},{y[i]}" '
                     f'fill="none" stroke="{"#A9D6BC" if estados[i - 1][2] == "ok" else "#DCE3EB"}" stroke-width="1.6"/>'
                     for i in range(1, len(estados)))
    puntos = "".join('<circle cx="{}" cy="{}" r="{}" fill="{}" stroke="{}" stroke-width="{}"/>'.format(
        x[i], y[i], 3.6 if p[2] in ("falta", "amb", "med") else 4.4, *_COLOR.get(p[2], ("#D3DBE5", "#D3DBE5")),
        2 if p[2] in ("falta", "amb", "med") else 0) for i, p in enumerate(estados))
    dicho = ", ".join(n for n, _, estado, _ in estados if estado == "ok")
    return (f'<svg class="tz-mini" viewBox="0 0 196 34" aria-hidden="true">{lineas}{puntos}</svg>'
            f'<span class="tb-sr">{dicho}</span>')
