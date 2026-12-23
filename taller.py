"""
taller.py - Repuesto y Taller, dentro de Estatus de Pago
================================================================================

Muestra el Sheet de Repuesto y Taller (secret TALLER_SHEET_ID), leído con su propia
llamada y su propia caché (sheets_io.cargar_taller): un fallo de Taller no toca
Tránsito ni Pagos. Abonar, marcar pagado y editar se hacen en la fila o en el pie de
la página; las dos vías usan las mismas funciones de escritura de sheets_io.

Capa: igual que pagos.py (importa de sheets_io hacia abajo). No importa pagos.py a
propósito: un cambio en Pagos no debe poder romper Taller.

Reglas (decididas el 12 oct 2026):
 - FECHA DE CORTE = fecha en que se pagó. Con fecha, el renglón está Pagado (misma
   regla que Pagos, decisión 9); sin fecha, está Pendiente.
 - Días sin pagar = (fecha de pago, o hoy si sigue pendiente) - fecha de la
   solicitud. Se calcula aquí: la columna DÍAS SIN PAGAR del Sheet no se lee.
 - Prioridad entera desde 1, sin tope de 4 (decisión 11); varias filas pueden compartirla; vacía va debajo.
   Orden: prioridad y, dentro de cada nivel, más días sin pagar primero.
 - USD y DOP son columnas separadas: nunca se suman entre sí.
 - Abonos (v5.44, columnas opcionales ABONADO US / ABONADO RD$): restante = monto
   pendiente - abonado (0 si ya está pagado). El monto pendiente es el original y no
   se reescribe. «Total por pagar» suma restantes.
"""

from __future__ import annotations

import re
from datetime import date
import unicodedata
from numbers import Real

import pandas as pd
import streamlit as st

from sheets_io import (
    COL_T_ABONO_DOP, COL_T_ABONO_USD, COLUMNAS_TALLER_ABONO, taller_abonar, taller_quitar_abonos,
    COL_T_CLIENTE, COL_T_CORTE, COL_T_DOP, COL_T_EMPRESA, COL_T_PRIORIDAD,
    COL_T_PROVEEDOR, COL_T_SOLICITUD, COL_T_USD, EMPRESA_ANTILLANA,
    EMPRESA_MOTOR_IBERICO, EMPRESA_TECNICARIBE, EMPRESAS_PAGO, MESES_ES_CORTO,
    ORDEN_SIN_PRIORIDAD, PRIORIDAD_MAX, color_prioridad, es_prioridad_valida, _norm_encabezado, a_numero, ahora_rd, cargar_taller, hoy_rd, parsear_fecha,
    snapshot_taller, taller_agregar, taller_editar, taller_limpiar, taller_marcar_pago,
)
from html import escape as _esc
from ui_encabezado import recordar_filtro, restaurar_filtro
import trazabilidad as tz
import ui_tablero as tb

# El Sheet puede traer "ANTILLANA" o "Antillana Comercial": ambas valen.
_EMPRESAS = {
    "antillana": EMPRESA_ANTILLANA, "antillana comercial": EMPRESA_ANTILLANA,
    "tecnicaribe": EMPRESA_TECNICARIBE, "motor iberico": EMPRESA_MOTOR_IBERICO,
}
_COLUMNAS = ["Fila", "Empresa", "Proveedor", "Prioridad", "Cliente", "Solicitud",
             "Pago", "Pagado", "Dias", "USD", "DOP", "Descripcion", "Departamento", "Local",
             "AbonadoUSD", "AbonadoDOP", "RestanteUSD", "RestanteDOP"]


_DIAS_SEMANA = r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo|lun|mar|mi[eé]|jue|vie|s[aá]b|dom)"


def _fecha_celda(v):
    """Fecha de una celda de Repuesto y Taller, con más tolerancia que parsear_fecha
    (que sigue igual para Embarques y Pagos). Además de lo que ya entiende, acepta
    hora al final ('14/10/2026 10:30 PM'), día de la semana ('miércoles 14 de octubre
    de 2026'), separado por espacios ('14 10 2026'), pegado ('14102026', '14oct2026')
    y mes en texto sin año ('14-oct', se asume el año en curso). Si nada sirve,
    devuelve None y la fila se avisa en pantalla en vez de quedar mal en silencio."""
    f = parsear_fecha(v)
    if f is not None or not isinstance(v, str):
        return f
    t = v.strip().lower()
    t = re.sub(r"[\s,;]*\d{1,2}:\d{2}(:\d{2})?(\.\d+)?\s*(a\.?\s?m\.?|p\.?\s?m\.?)?\s*$", "", t)   # hora al final
    t = re.sub(r"^\s*" + _DIAS_SEMANA + r"\.?[\s,]*", "", t)                                   # día de la semana
    t = t.strip()
    f = parsear_fecha(t)
    if f is not None:
        return f
    m = re.fullmatch(r"(\d{1,2})[\s./-]+(\d{1,2})[\s./-]+(\d{2,4})", t)                          # 14 10 2026
    if not m:
        m = re.fullmatch(r"(\d{2})(\d{2})(\d{4})", t)                                             # 14102026
    if m:
        d, mo, a = int(m[1]), int(m[2]), int(m[3])
        a += 2000 if a < 100 else 0
        try:
            return date(a, mo, d)
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{1,2})\s*([a-záéíóú]{3,})\.?\s*(\d{2,4})", t)                          # 14oct2026
    if m:
        return parsear_fecha(f"{m[1]} {m[2]} {m[3]}")
    m = re.fullmatch(r"(\d{1,2})[\s./-]*([a-záéíóú]{3,})\.?", t)                                   # 14-oct
    if m:
        return parsear_fecha(f"{m[1]} {m[2]} {hoy_rd().year}")
    return None


def _plano(v):
    """pandas puede entregar escalares de numpy; se pasan a Python puro."""
    return v.item() if hasattr(v, "item") else v


def _texto(v) -> str:
    v = _plano(v)
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _clave_empresa(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


def _monto(v):
    v = _plano(v)
    if isinstance(v, Real) and not isinstance(v, bool):
        return float(v)
    return a_numero(v)


def _prioridad(texto):
    try:
        n = float(texto)
        return int(n) if es_prioridad_valida(n) else None
    except (ValueError, OverflowError):
        return None


def _restante(monto, abonado, pagado: bool):
    """Lo que falta por pagar en una moneda (None si el renglón no usa esa moneda)."""
    if monto is None and not abonado:
        return None
    if pagado:
        return 0.0
    resto = round((monto or 0.0) - (abonado or 0.0), 2)
    return max(resto, 0.0) if abonado else resto


def enriquecer_taller(df: pd.DataFrame, hoy):
    """Devuelve (DataFrame limpio, avisos sobre los datos del Sheet)."""
    filas, avisos = [], []
    # Columnas opcionales del formato de Repuesto: si el Sheet no las tiene, quedan vacías.
    def _busca(clave):
        return next((c for c in df.columns if _norm_encabezado(c) == clave), None)
    col_desc, col_dep, col_loc = _busca("descripcion"), _busca("departamento"), _busca("localfabrica")
    for _, r in df.iterrows():
        prov, cli = _texto(r.get(COL_T_PROVEEDOR)), _texto(r.get(COL_T_CLIENTE))
        usd, dop = _monto(r.get(COL_T_USD)), _monto(r.get(COL_T_DOP))
        if not prov and not cli and usd is None and dop is None:
            continue  # fila preparada y todavía en blanco
        n = int(r["FilaSheet"])
        sol_crudo, pago_crudo = _plano(r.get(COL_T_SOLICITUD)), _plano(r.get(COL_T_CORTE))
        sol, pago = _fecha_celda(sol_crudo), _fecha_celda(pago_crudo)
        emp_txt, prio_txt = _texto(r.get(COL_T_EMPRESA)), _texto(r.get(COL_T_PRIORIDAD))
        emp, prio = _EMPRESAS.get(_clave_empresa(emp_txt), ""), _prioridad(prio_txt)
        if emp_txt and not emp:
            avisos.append(f"Fila {n}: empresa '{emp_txt}' no reconocida.")
        if prio_txt and prio is None:
            avisos.append(f"Fila {n}: prioridad '{prio_txt}' no válida (usa un entero desde 1).")
        if sol is None:
            avisos.append(f"Fila {n}: " + (f"fecha de solicitud '{_texto(sol_crudo)}' no válida; no se cuentan días."
                                           if _texto(sol_crudo) else "sin fecha de solicitud; no se cuentan días."))
        if pago is None and _texto(pago_crudo):
            avisos.append(f"Fila {n}: fecha de pago '{_texto(pago_crudo)}' no válida; se toma como pendiente.")
        elif pago and sol and pago < sol:   # sin 'sol' la comparación lanzaba TypeError y tumbaba la vista
            avisos.append(f"Fila {n}: la fecha de corte es anterior a la solicitud.")
        if usd is None and dop is None:
            avisos.append(f"Fila {n}: sin monto.")
        dias = None if sol is None else max(0, ((pago or hoy) - sol).days)
        abonos = {}
        for etq, col, monto in (("US$", COL_T_ABONO_USD, usd), ("RD$", COL_T_ABONO_DOP, dop)):
            texto = _texto(r.get(col))
            abonado = _monto(r.get(col)) if texto else None
            if texto and (abonado is None or abonado < 0):
                avisos.append(f"Fila {n}: abonado en {etq} '{texto}' no válido; no se descuenta.")
                abonado = None
            elif abonado and round(abonado - (monto or 0.0), 2) > 0:
                avisos.append(f"Fila {n}: lo abonado en {etq} es mayor que el monto pendiente.")
            abonos[etq] = abonado
        rest_usd = _restante(usd, abonos["US$"], pago is not None)
        rest_dop = _restante(dop, abonos["RD$"], pago is not None)
        if pago is None and any(abonos.values()) and (rest_usd or 0) <= 0 and (rest_dop or 0) <= 0:
            avisos.append(f"Fila {n}: los abonos cubren todo el monto pero no tiene fecha de pago.")
        filas.append({"Fila": n, "Empresa": emp or "Sin empresa",
                      "Proveedor": prov or "(sin proveedor)", "Prioridad": prio,
                      "Cliente": cli, "Solicitud": sol, "Pago": pago,
                      "Pagado": pago is not None, "Dias": dias, "USD": usd, "DOP": dop,
                      "Descripcion": _texto(r.get(col_desc)) if col_desc else "",
                      "Departamento": _texto(r.get(col_dep)) if col_dep else "",
                      "Local": _texto(r.get(col_loc)) if col_loc else "",
                      "AbonadoUSD": abonos["US$"], "AbonadoDOP": abonos["RD$"],
                      "RestanteUSD": rest_usd, "RestanteDOP": rest_dop})
    out = pd.DataFrame(filas, columns=_COLUMNAS)
    for c in ("Prioridad", "Dias", "USD", "DOP", "AbonadoUSD", "AbonadoDOP", "RestanteUSD", "RestanteDOP"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out, avisos


@st.cache_data(max_entries=4, show_spinner=False)
def _enriquecer_leido(llave: str, _df, hoy):
    """enriquecer_taller una vez por lectura (`llave` la identifica) y no en cada clic (v5.63)."""
    return enriquecer_taller(_df, hoy)


def ordenar_taller(df: pd.DataFrame) -> pd.DataFrame:
    """Prioridad primero (1 arriba, sin prioridad al final); dentro de cada nivel,
    más días sin pagar primero; sin contador de días después."""
    clave = pd.DataFrame({"p": df["Prioridad"].fillna(ORDEN_SIN_PRIORIDAD), "s": df["Dias"].isna(),
                          "d": -df["Dias"].fillna(0), "f": df["Fila"]}, index=df.index)
    return df.loc[clave.sort_values(["p", "s", "d", "f"]).index]


def _ini_monto(x) -> float:
    return 0.0 if x is None or pd.isna(x) else float(x)


def _num_o_none(x):
    return None if not x else float(x)


def _campos(prefijo: str, ini: dict) -> dict:
    """Campos comunes de agregar/editar (dentro de un st.form)."""
    emp = ini.get("Empresa")
    c1, c2 = st.columns(2)
    empresa = c1.selectbox("Empresa", EMPRESAS_PAGO, key=f"{prefijo}_emp",
                           index=EMPRESAS_PAGO.index(emp) if emp in EMPRESAS_PAGO else None)
    proveedor = c2.text_input("Proveedor", value=ini.get("Proveedor", ""), key=f"{prefijo}_prov", max_chars=120)
    c3, c4 = st.columns(2)
    p = ini.get("Prioridad")
    # Vacío = sin prioridad. Entero libre desde 1 (sin tope de 4).
    prio_num = c3.number_input("Prioridad (vacío = sin prioridad)", min_value=1, max_value=PRIORIDAD_MAX,
                               step=1, key=f"{prefijo}_prio",
                               value=int(p) if p is not None and not pd.isna(p) else None)
    prioridad = None if prio_num is None else int(prio_num)
    cliente = c4.text_input("Cliente", value=ini.get("Cliente", ""), key=f"{prefijo}_cli", max_chars=120)
    c5, c6, c7 = st.columns(3)
    # max_value nunca por debajo del valor inicial: una fecha futura tecleada en el
    # Sheet hacía fallar el formulario entero al seleccionar ese renglón. Guardar una
    # fecha futura lo sigue rechazando la validación de sheets_io.
    sol_ini = ini.get("Solicitud") or hoy_rd()
    solicitud = c5.date_input("Fecha de la solicitud", value=sol_ini,
                              max_value=max(hoy_rd(), sol_ini), format="DD/MM/YYYY", key=f"{prefijo}_sol")
    # Un monto negativo solo puede venir tecleado en el Sheet (p. ej. una nota de crédito). Con mínimo 0
    # fijo, seleccionar ese renglón tumbaba la pestaña; ahora el campo lo muestra y guardar lo sigue
    # rechazando con su mensaje (_validar_taller). Mismo arreglo que Pagos (DECISIONS #28).
    usd_ini, dop_ini = _ini_monto(ini.get("USD")), _ini_monto(ini.get("DOP"))
    usd = c6.number_input("USD pendiente (solo dólares)", min_value=0.0 if usd_ini >= 0 else None, step=0.01,
                          format="%.2f", value=usd_ini, key=f"{prefijo}_usd")
    dop = c7.number_input("DOP pendiente (solo pesos)", min_value=0.0 if dop_ini >= 0 else None, step=0.01,
                          format="%.2f", value=dop_ini, key=f"{prefijo}_dop")
    return {"empresa": empresa, "proveedor": proveedor, "prioridad": prioridad, "cliente": cliente,
            "solicitud": solicitud, "usd": _num_o_none(usd), "dop": _num_o_none(dop)}


def _sin_formula(texto: str) -> str:
    """Streamlit lee dos signos $ en un mensaje como una fórmula matemática."""
    return texto.replace("$", "\\$")


def _cifras(fila: dict, campo: str) -> list:
    """['US$ 1.00', 'RD$ 2.00'] con lo que haya en '<campo>USD' / '<campo>DOP' mayor que 0."""
    return [f"{etq} {fila[campo + m]:,.2f}" for etq, m in (("US$", "USD"), ("RD$", "DOP"))
            if not pd.isna(fila.get(campo + m)) and fila[campo + m] > 0]


def _tomar(datos_raw: pd.DataFrame, df: pd.DataFrame, n: int, clave: str):
    """Datos y huella del renglón `n`, tomados UNA vez (al seleccionarlo o al abrir su formulario) y guardados
    en session_state[clave]. La escritura compara esa huella con el Sheet en vivo. None si ya no está."""
    sel = st.session_state.get(clave)
    if not sel or sel["fila"] != n:
        crudo = datos_raw[datos_raw["FilaSheet"] == n]
        if crudo.empty:
            st.warning("Ese renglón ya no está. Pulsa ↻ Actualizar.")
            return None
        sel = {"fila": n, "snap": snapshot_taller(crudo.iloc[0]), "vals": df[df["Fila"] == n].iloc[0].to_dict()}
        st.session_state[clave] = sel
    return sel


def _elegir(filas: pd.DataFrame, clave_sel: str, clave_huella: str, clave_recargar: str, datos_raw, df):
    """Selector de renglón de los formularios del pie. Devuelve lo mismo que _tomar, o None."""
    etiquetas = {r.Fila: f"Fila {r.Fila} · {r.Proveedor} · {r.Empresa}" + (" · Pagado" if r.Pagado else "")
                 for r in filas.itertuples()}
    n = st.selectbox("Renglón", list(filas["Fila"]), index=None, format_func=etiquetas.get,
                     placeholder="Elige un renglón", key=clave_sel)
    if n is None:
        st.session_state.pop(clave_huella, None)
        return None
    sel = _tomar(datos_raw, df, n, clave_huella)
    if sel and st.button("Recargar este renglón", key=clave_recargar):
        st.session_state.pop(clave_huella, None)
        st.rerun()
    return sel


def _abono(datos_raw: pd.DataFrame, df: pd.DataFrame, v: int):
    """Pestaña «Registrar abono»: solo renglones pendientes."""
    pend = ordenar_taller(df[~df["Pagado"]]) if not df.empty else df
    if pend.empty:
        st.info("No hay renglones pendientes.")
        return
    sel = _elegir(pend, f"tbo_sel_{v}", "taller_snap_abono", f"tbo_rec_{v}", datos_raw, df)
    if sel:
        _form_abono(datos_raw, sel, v)


def _form_abono(datos_raw: pd.DataFrame, sel: dict, v: int, pre: str = ""):
    """Registrar o borrar abonos de un renglón. `pre` distingue las claves del formulario de la fila."""
    n, ini = sel["fila"], sel["vals"]
    monedas = [(etq, clave, ini["Restante" + clave]) for etq, clave, col in
               (("US$", "USD", COL_T_ABONO_USD), ("RD$", "DOP", COL_T_ABONO_DOP))
               if col in datos_raw.columns and not pd.isna(ini["Restante" + clave]) and ini["Restante" + clave] > 0]
    if not monedas:
        st.info("Este renglón no tiene restante por abonar.")
    else:
        columnas = st.columns(len(monedas) + 1)
        montos = {}
        for columna, (etq, clave, _) in zip(columnas, monedas):
            montos[clave] = columna.number_input(f"Abono {etq}", min_value=0.0, step=0.01, format="%.2f",
                                                 value=0.0, key=f"{pre}tbo_{clave}_{v}_{n}")
        fecha = columnas[-1].date_input("Fecha del abono", value=hoy_rd(), max_value=hoy_rd(),
                                        format="DD/MM/YYYY", key=f"{pre}tbo_fec_{v}_{n}")
        lineas, excede = [], False
        for etq, clave, resto in monedas:
            despues = round(resto - (montos[clave] or 0), 2)
            excede = excede or despues < 0
            lineas.append(f"Restante actual: **{etq} {resto:,.2f}** → después de este abono: "
                          f"**{etq} {max(despues, 0):,.2f}**")
        if excede:
            st.warning("El abono es mayor que el restante.")
        else:
            total = sum(round(resto - (montos[clave] or 0), 2) for _, clave, resto in monedas)
            if total <= 0:
                lineas.append("Con este abono el renglón queda **Pagado** con la fecha del abono.")
            st.info(_sin_formula("  \n".join(lineas)))
        if st.button("Registrar abono", type="primary", key=f"{pre}tbo_ok_{v}_{n}"):
            _resultado(*taller_abonar(n, sel["snap"], montos.get("USD"), montos.get("DOP"), fecha))
    abonado = _cifras(ini, "Abonado")
    if abonado:
        st.caption(_sin_formula("Abonado hasta ahora: " + " · ".join(abonado)
                                + ". La fecha de cada abono queda en la bitácora."))
        confirmo = st.checkbox("Confirmo borrar los abonos de este renglón (para corregir un error)",
                               key=f"{pre}tbo_del_ok_{v}_{n}")
        if st.button("Borrar abonos", disabled=not confirmo, key=f"{pre}tbo_del_{v}_{n}"):
            _resultado(*taller_quitar_abonos(n, sel["snap"]))


def _form_pago(sel: dict, v: int, pre: str = ""):
    """Marcar pagado (o corregir la fecha) y, si ya lo estaba, quitar el pago."""
    n, ini = sel["fila"], sel["vals"]
    pc1, pc2, pc3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    pago_ini = ini.get("Pago") or hoy_rd()
    fpago = pc1.date_input("Fecha de pago", value=pago_ini, max_value=max(hoy_rd(), pago_ini),
                           format="DD/MM/YYYY", key=f"{pre}tpg_{v}_{n}")
    if pc2.button("Marcar pagado", key=f"{pre}tpm_{v}_{n}", type="primary" if pre else "secondary"):
        _resultado(*taller_marcar_pago(n, sel["snap"], fpago))
    if ini.get("Pagado") and pc3.button("Quitar pago", key=f"{pre}tpq_{v}_{n}"):
        _resultado(*taller_marcar_pago(n, sel["snap"], None))


def _form_editar(sel: dict, v: int, pre: str = ""):
    n, ini = sel["fila"], sel["vals"]
    abonado = _cifras(ini, "Abonado")
    if abonado:
        st.caption(_sin_formula("Este renglón tiene abonos (" + " · ".join(abonado) + "). El monto pendiente "
                                "es el original: no le restes los abonos."))
    with st.form(f"{pre}taller_form_edit_{v}_{n}", border=not pre):
        datos = _campos(f"{pre}ted_{v}_{n}", ini)
        if st.form_submit_button("Guardar cambios", type="primary"):
            datos["corte"] = ini.get("Pago")      # el pago se maneja aparte
            _resultado(*taller_editar(n, sel["snap"], datos))


def _resultado(ok: bool, msg: str):
    """Tras escribir: sube la versión (reinicia formularios y selección) y recarga."""
    if ok:
        st.session_state["taller_v"] = st.session_state.get("taller_v", 0) + 1
        st.session_state.pop("taller_snap", None)
        st.session_state.pop("taller_snap_abono", None)
        st.session_state.pop("taller_snap_fila", None)
        st.session_state.pop("taller_accion", None)
        st.session_state["taller_msg"] = msg
        st.rerun()
    else:
        st.error(_sin_formula(msg))


def _gestion(datos_raw: pd.DataFrame, df: pd.DataFrame):
    """Agregar / editar / pagar / vaciar. Solo rol taller o admin (se vuelve a
    verificar dentro de cada función de escritura)."""
    v = st.session_state.get("taller_v", 0)
    con_abonos = any(c in datos_raw.columns for c in COLUMNAS_TALLER_ABONO)
    nombres = ["Agregar"] + (["Registrar abono"] if con_abonos else []) + ["Editar / pagar / vaciar"]
    pestanas = st.tabs(nombres)
    t_add, t_edit = pestanas[0], pestanas[-1]
    if con_abonos:
        with pestanas[1]:
            _abono(datos_raw, df, v)
    with t_add:
        with st.form(f"taller_form_add_{v}"):
            nuevo = _campos(f"tad_{v}", {})
            if st.form_submit_button("Agregar", type="primary"):
                _resultado(*taller_agregar(nuevo))
    with t_edit:
        if df.empty:
            st.info("No hay renglones para editar.")
            return
        sel = _elegir(ordenar_taller(df), f"taller_sel_{v}", "taller_snap", f"taller_rec_{v}", datos_raw, df)
        if not sel:
            return
        n = sel["fila"]
        st.caption("Datos tal como estaban al seleccionar el renglón. Si alguien lo cambia en el Sheet, "
                   "guardar se rechaza para no pisar su cambio.")
        _form_editar(sel, v)
        st.markdown(tb.titulo("Pago"), unsafe_allow_html=True)
        _form_pago(sel, v)
        st.markdown(tb.titulo("Eliminar"), unsafe_allow_html=True)
        ok = st.checkbox("Confirmo vaciar este renglón (queda en la bitácora)", key=f"tel_ok_{v}_{n}")
        if st.button("Vaciar renglón", disabled=not ok, key=f"tel_{v}_{n}"):
            _resultado(*taller_limpiar(n, sel["snap"]))


# --- Vista (mismas piezas que Embarques: ui_tablero) -----------------
DIAS_ROJO = 30   # más de 30 días sin pagar: el contador sale en rojo
_ESTATUS = ["Pendiente", "Pagado", "Todos"]
_ESTATUS_INICIAL = "Pendiente"   # v6.2: abre en lo que se debe, como Embarques


def _fd(d) -> str:
    return "—" if d is None or pd.isna(d) else f"{d.day:02d} {MESES_ES_CORTO[d.month]} {d.year}"


def _montos(r, campo: str, separador: str = " · ") -> str:
    """'US$ 1.00 · RD$ 2.00' con lo que haya en '<campo>USD' / '<campo>DOP' (las monedas nunca se suman)."""
    return separador.join(f"{etq} {v:,.2f}" for etq, v in (("US$", getattr(r, campo + "USD")), ("RD$", getattr(r, campo + "DOP")))
                          if not pd.isna(v) and v)


def _html_renglon(r, estatus: str, con_abonos: bool, abierta: bool = False) -> str:
    """Un renglón como fila. Al abrirla: Solicitud → Abonado → Restante → Pagado y lo que no cabe."""
    hay = lambda d: d is not None and not pd.isna(d)   # noqa: E731
    numero = lambda x: "" if pd.isna(x) or not x else f"{x:,.2f}"   # noqa: E731
    dias = None if pd.isna(r.Dias) else int(r.Dias)
    rojo = not r.Pagado and dias is not None and dias > DIAS_ROJO
    cuanto = "" if dias is None else "1 día" if dias == 1 else f"{dias} días"
    prio = "" if pd.isna(r.Prioridad) else int(r.Prioridad)
    if prio:
        prio = f'<span class="tb-prio{" uno" if prio == 1 else "" if color_prioridad(prio) == color_prioridad(1) else " media"}">{prio}</span>'
    pago = f'<span class="tb-verde">{_fd(r.Pago) if estatus == "Pagado" else "Pagado"}</span>'
    # En «Todos» la columna es la prioridad, igual que en Pendiente; que ya se pagó se dice junto a los días.
    en_dias = f'<span class="tb-n {"tb-rojo" if rojo else ""}">{cuanto}</span>'
    if r.Pagado and estatus == "Todos":
        en_dias = pago + (f"<small>en {cuanto}</small>" if cuanto else "")
    monto = _montos(r, "")
    abonado = _montos(r, "Abonado")
    pasos = [("Solicitud", _fd(r.Solicitud) if hay(r.Solicitud) else "sin fecha", "ok", "documento")]
    if r.Pagado:
        pasos += [("Monto", monto, "ok", "dinero"), ("Pagado", _fd(r.Pago), "ok final", "listo")]
    else:
        if con_abonos:
            pasos.append(("Abonado", abonado or "sin abonos", "ok" if abonado else "no", "dinero"))
        pasos += [("Restante" if con_abonos else "Por pagar", _montos(r, "Restante"), "falta" if rojo else "pend", "dinero"),
                  ("Pagado", "", "no", "listo")]
    datos = tb.datos_fila([("Empresa", r.Empresa, True), ("Cliente", r.Cliente, True), ("Descripción", r.Descripcion),
                           ("Departamento", r.Departamento), ("Local o fábrica", r.Local),
                           ("Monto original", monto if abonado and not r.Pagado else ""),
                           ("Prioridad", int(r.Prioridad) if r.Pagado and prio else "")], amplia=True)
    # Lo pagado muestra su monto; lo pendiente, lo que falta (igual al monto si no tiene abonos).
    usd, dop = (r.USD, r.DOP) if r.Pagado else (r.RestanteUSD, r.RestanteDOP)
    # Lo ya abonado se ve sin abrir la fila, debajo del restante de su moneda.
    nota = lambda n, m: f'<small class="tb-verde tb-ab">Abono {m} {numero(n)}</small>' if not r.Pagado and hay(n) and n > 0 else ""   # noqa: E731
    abono_usd, abono_dop = nota(r.AbonadoUSD, "US$"), nota(r.AbonadoDOP, "RD$")
    prov, emp = _esc(str(r.Proveedor)), _esc(str(r.Empresa))
    color = "tb-rojo" if rojo else ""
    return tb.html_fila(
        "tb-gR",
        [f'<b>{prov}</b><small class="tb-cq">{emp}</small>', (emp, "tb-dq"), pago if estatus == "Pagado" else prio, (_esc(str(r.Cliente)), "tb-dq"),
         (_fd(r.Solicitud) if hay(r.Solicitud) else "", "tb-n"), en_dias,
         (f"<b>{numero(usd)}</b>{abono_usd}", "tb-d tb-n"), (f"<b>{numero(dop)}</b>{abono_dop}", "tb-d tb-n")],
        [(f"<b>{prov}</b>", pago if r.Pagado else prio),
         (f'<span class="tb-gris">{emp}</span>', f'<span class="{color}">{cuanto}</span>'),
         (f'<span class="tb-gris">{"Solicitud " + _fd(r.Solicitud) if hay(r.Solicitud) else ""}</span>',
          f'<b class="tb-n">{_montos(r, "" if r.Pagado else "Restante", "<br>")}</b>{abono_usd}{abono_dop}')],
        f'<div class="tb-det">{tz.html_ruta_libre(pasos)}{datos}</div>', abierta)


def _alternar(n: int, tipo: str):
    st.session_state["taller_accion"] = None if st.session_state.get("taller_accion") == (n, tipo) else (n, tipo)
    st.session_state.pop("taller_snap_fila", None)   # la huella se toma de nuevo al abrir


def _acciones(datos_raw: pd.DataFrame, df: pd.DataFrame, r, con_abonos: bool):
    """Lo más usado sin salir de la fila, con los mismos formularios del pie; solo se dibuja el que esté abierto."""
    v, n = st.session_state.get("taller_v", 0), r.Fila
    actual = st.session_state.get("taller_accion")
    actual = actual[1] if actual and actual[0] == n else None
    if r.Pagado:
        rotulos = {"pago": "Corregir pago", "editar": "Editar"}
    else:
        rotulos = {**({"abono": "Registrar abono"} if con_abonos else {}), "pago": "Marcar pagado", "editar": "Editar"}
    with st.container(horizontal=True, horizontal_alignment="center", vertical_alignment="center"):
        for i, (tipo, rotulo) in enumerate(rotulos.items()):
            st.button(rotulo, key=f"tfila_{tipo}_{v}_{n}", type="secondary" if not i and not r.Pagado else "tertiary",
                      on_click=_alternar, args=(n, tipo))
    if actual in rotulos:
        with st.container(key=f"tbform_taller_{n}", border=True):
            sel = _tomar(datos_raw, df, n, "taller_snap_fila")
            if sel and actual == "abono":
                _form_abono(datos_raw, sel, v, "f_")
            elif sel and actual == "pago":
                _form_pago(sel, v, "f_")
            elif sel:
                _form_editar(sel, v, "f_")


def _contenedores(pagados: pd.DataFrame, pend: pd.DataFrame, estatus: str) -> None:
    """Pendientes y Pagados fijan el Estatus; tocar el activo vuelve al inicial."""
    con_ambas = pagados[pagados["Dias"].notna()]
    uno = lambda n: "solicitud" if n == 1 else "solicitudes"   # noqa: E731
    # \\$: dentro de un botón, dos «$» en el mismo texto se dibujarían como fórmula.
    tocado = tb.contenedores("taller", [
        dict(id="Pendiente", titulo="Pendientes", valor=len(pend), pie=uno(len(pend)), color="azul",
             activo=estatus == _ESTATUS_INICIAL, base=True),
        dict(id="promedio", titulo="Promedio de pago", valor=f"{con_ambas['Dias'].mean():.0f}" if len(con_ambas) else "—",
             pie="días", color="indigo", fijo=True),
        dict(id="Pagado", titulo="Pagados", valor=len(pagados), pie=uno(len(pagados)), color="verde", activo=estatus == "Pagado"),
        dict(id="total", titulo="Total por pagar", valor=f"RD\\$ {pend['RestanteDOP'].sum():,.2f}",
             pie=f"US\\$ {pend['RestanteUSD'].sum():,.2f}", color="marino", doble=True, fijo=True),
    ])
    if tocado in ("Pendiente", "Pagado"):
        # el selector Estatus ya se dibujó en esta pasada: el cambio se aplica al empezar la siguiente
        st.session_state["taller_ir"] = _ESTATUS_INICIAL if tocado == estatus else tocado
        tb.recargar()


def _limpiar_filtros():
    for clave, valor in (("taller_empresa", "Todas"), ("taller_estatus", _ESTATUS_INICIAL), ("taller_mes", "Todos")):
        st.session_state[clave] = st.session_state[clave + "_ult"] = valor


def _diagnostico(crudo: pd.DataFrame) -> None:
    """Qué leyó la app del Sheet: cuántas celdas con dato hay por columna reconocida y
    qué encabezados no reconoció. Solo lo ven admin y Repuesto y Taller; sirve para
    separar 'el Sheet no tiene el dato' de 'la app no lo está leyendo'."""
    reconocidas = [COL_T_EMPRESA, COL_T_PROVEEDOR, COL_T_PRIORIDAD, COL_T_CLIENTE,
                   COL_T_SOLICITUD, "DÍAS SIN PAGAR", COL_T_CORTE, COL_T_USD, COL_T_DOP] + COLUMNAS_TALLER_ABONO
    with st.expander("Diagnóstico de lectura"):
        filas = []
        for c in reconocidas:
            n = 0 if c not in crudo.columns else int(sum(1 for v in crudo[c] if _texto(v) != ""))
            filas.append({"Columna que usa la app": c, "Celdas con dato": n})
        st.dataframe(pd.DataFrame(filas), hide_index=True)
        otras = [c for c in crudo.columns if c not in reconocidas and c != "FilaSheet"]
        st.caption("Encabezados del Sheet que la app no usa (se ignoran): " + (", ".join(map(str, otras)) or "ninguno"))
        con_pago = crudo[[_texto(v) != "" for v in crudo[COL_T_CORTE]]] if COL_T_CORTE in crudo.columns else crudo.iloc[0:0]
        if con_pago.empty:
            st.caption("No hay ninguna celda con dato en la columna de fecha de pago (FECHA DE PAGO / FECHA DE CORTE).")
        else:
            st.caption("Valores crudos leídos en fecha de pago (fila del Sheet → valor):")
            for _, r in con_pago.head(10).iterrows():
                v = _plano(r[COL_T_CORTE])
                st.write(f"Fila {int(r['FilaSheet'])} → {v!r} → " + (str(_fecha_celda(v)) if _fecha_celda(v) else "no se entiende como fecha"))


def panel_taller(puede_escribir: bool):
    """Vista de Taller: contenido de la pestaña «Repuesto y Taller» de Estatus de Pagos."""
    with st.spinner("Leyendo Repuesto y Taller…"):
        datos = cargar_taller()
    if datos["error"]:
        st.error(datos["error"])
        return
    df, avisos = _enriquecer_leido((datos["hora"] or ahora_rd()).isoformat(), datos["df"], hoy_rd())
    if st.session_state.get("taller_msg"):
        st.success(_sin_formula(st.session_state.pop("taller_msg")))
    if datos["aviso"]:
        st.warning(datos["aviso"])
    if df.empty:
        st.info("El Sheet de Repuesto y Taller todavía no tiene filas con datos.")
        if puede_escribir:
            _gestion(datos["df"], df)
        return

    if st.session_state.get("taller_ir"):
        st.session_state["taller_estatus"] = st.session_state.pop("taller_ir")
    restaurar_filtro("taller_empresa", ["Todas"] + EMPRESAS_PAGO, "Todas")
    empresa = st.session_state["taller_empresa"]      # manda sobre las opciones de Mes
    vista = df if empresa == "Todas" else df[df["Empresa"] == empresa]
    meses = sorted({(d.year, d.month) for d in vista["Solicitud"] if d is not None and not pd.isna(d)})
    opciones_mes = ["Todos"] + [f"{MESES_ES_CORTO[m]} {a}" for a, m in meses]
    restaurar_filtro("taller_mes", opciones_mes, "Todos")   # antes de crear el widget
    restaurar_filtro("taller_estatus", list(_ESTATUS), _ESTATUS_INICIAL)
    with st.container(key="tbflt_taller", horizontal=True):
        st.selectbox("Empresa", ["Todas"] + EMPRESAS_PAGO, key="taller_empresa")
        estatus = st.selectbox("Estatus", _ESTATUS, key="taller_estatus")
        mes = st.selectbox("Mes de solicitud", opciones_mes, key="taller_mes")
        for clave in ("taller_empresa", "taller_estatus", "taller_mes"):
            recordar_filtro(clave)
        st.button("Limpiar", key="taller_limpiar", on_click=_limpiar_filtros)
        tb.pie_filtros({"taller_empresa": "Todas", "taller_estatus": _ESTATUS_INICIAL, "taller_mes": "Todos"})
    if mes != "Todos":
        a_sel, m_sel = next((a, m) for a, m in meses if f"{MESES_ES_CORTO[m]} {a}" == mes)
        vista = vista[vista["Solicitud"].apply(
            lambda d: d is not None and not pd.isna(d) and d.year == a_sel and d.month == m_sel)]

    pagados, pend = vista[vista["Pagado"]], vista[~vista["Pagado"]]
    _contenedores(pagados, pend, estatus)
    con_abonos = any(c in datos["df"].columns for c in COLUMNAS_TALLER_ABONO)
    pend, pagados = ordenar_taller(pend), pagados.sort_values("Pago", ascending=False)
    mostrar = {"Pendiente": pend, "Pagado": pagados, "Todos": pd.concat([pend, pagados])}[estatus]
    n = tb.filas_a_la_vista("taller", (empresa, estatus, mes))
    que = {"Pendiente": "restante" if con_abonos else "pendiente", "Pagado": "pagado", "Todos": ""}[estatus]
    cabeza = tb.encabezado_tabla(
        "tb-gR", ["Proveedor", ("Empresa", "tb-dq"), "Pagado el" if estatus == "Pagado" else "Prioridad",
                  ("Cliente", "tb-dq"), "Solicitud", "Tardó" if estatus == "Pagado" else "Días sin pagar",
                  (f"US$ {que}".strip(), "tb-d"), (f"RD$ {que}".strip(), "tb-d")],
        tb.titulo({"Pendiente": "Pendientes por antigüedad", "Pagado": "Pagados", "Todos": "Todas las solicitudes"}[estatus]))
    with st.container(key="tbl_taller", gap=None):
        if mostrar.empty:
            st.markdown(cabeza + '<div class="tb-vacio">Ninguna solicitud coincide con este filtro.</div>', unsafe_allow_html=True)
        elif not puede_escribir:
            st.markdown(cabeza + "".join(_html_renglon(r, estatus, con_abonos) for r in mostrar.head(n).itertuples()),
                        unsafe_allow_html=True)
        else:
            st.markdown(cabeza, unsafe_allow_html=True)
            for r in mostrar.head(n).itertuples():
                with tb.fila_con_acciones(f"taller_{r.Fila}", _html_renglon(r, estatus, con_abonos), horizontal=False):
                    _acciones(datos["df"], df, r, con_abonos)
    if len(mostrar) > n:
        with st.container(key="tblnk_taller", horizontal=True):
            tb.ver_mas("taller", len(mostrar), n)

    with st.container(key="tbmas_taller"):
        if puede_escribir:
            with st.expander("Agregar y corregir solicitudes"):
                _gestion(datos["df"], df)
        if avisos:
            with st.expander(f"Datos por revisar en el Sheet ({len(avisos)})"):
                for a in avisos[:50]:
                    st.write(a)
                if len(avisos) > 50:
                    st.write(f"… y {len(avisos) - 50} más.")
        if puede_escribir:
            _diagnostico(datos["df"])
