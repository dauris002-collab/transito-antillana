"""Pruebas de punta a punta: la app completa (login → secciones → escrituras)
contra un Google Sheet falso en memoria. No tocan la red ni el Sheet real."""
from datetime import date, timedelta

import re
import pytest

import sheets_io as sio
from conftest import abrir_app, boton, ir, sin_errores

HOY = sio.hoy_rd
ADMIN = ["Dashboard", "Analítica", "Agregar", "Editar", "Carga masiva", "Histórico", "Estatus de Pago", "Herramientas"]
VIEWER = ["Dashboard", "Analítica", "Histórico", "Estatus de Pago"]


def escrituras_fuera_de_log(libro):
    """Estado de todas las pestañas menos la bitácora (para comprobar 'no escribió nada')."""
    return {h.title: (dict(h.celdas), h.col_count) for h in libro.hojas if h.title != "Log"}


def fila_de(hoja, bl):
    col = hoja.columna("BL")
    return next(r for r in range(2, 500) if str(hoja.real(r, col)) == bl)


def filas_con(hoja, bl):
    col = hoja.columna("BL")
    return [r for r in range(2, 500) if str(hoja.real(r, col)).strip().lower() == bl.lower()]


def ver_puerto(at):
    at.session_state["categoria_activa"] = "Puerto/Aeropuerto · Estatus"
    at.run()
    return at


# ------------------------------------------------------------------ acceso
def test_pin_incorrecto_no_entra(libros):
    at = abrir_app("9999")
    assert "rol" not in at.session_state
    assert any("PIN incorrecto" in e.value for e in at.error)


@pytest.mark.parametrize("pin,rol,secciones", [("1111", "admin", ADMIN), ("2222", "viewer", VIEWER),
                                               ("333333", "taller", VIEWER)])
def test_cada_rol_ve_sus_secciones_sin_errores(libros, pin, rol, secciones):
    at = abrir_app(pin)
    assert at.session_state["rol"] == rol
    # v5.57: .options devuelve el rótulo visible; la clave "Dashboard" se muestra como «Tránsito».
    assert list(at.segmented_control(key="seccion_actual").options) == [
        "Tránsito" if s == "Dashboard" else s for s in secciones]
    for s in secciones:
        ir(at, s)
        sin_errores(at)


def test_viewer_no_puede_saltar_a_seccion_de_admin(libros):
    at = abrir_app("2222", "Herramientas")
    assert at.session_state["seccion_actual"] == "Dashboard"


def test_viewer_nunca_escribe(libros):
    antes = escrituras_fuera_de_log(libros.LIBRO)
    antes_t = escrituras_fuera_de_log(libros.TALLER)
    at = abrir_app("2222")
    for s in VIEWER:
        ir(at, s)
    ver_puerto(ir(at, "Dashboard"))
    ir(at, "Estatus de Pago")
    sin_errores(at)
    assert escrituras_fuera_de_log(libros.LIBRO) == antes
    assert escrituras_fuera_de_log(libros.TALLER) == antes_t
    etiquetas = " ".join(str(b.label) for b in at.button)
    for prohibido in ("Confirmar declaración", "Guardar", "Eliminar", "Marcar pagado", "Agregar"):
        assert prohibido not in etiquetas


# ------------------------------------------------------- flujo de un embarque
def test_flujo_completo_alta_llegada_declaracion_almacen_reversa(libros):
    libro = libros.LIBRO
    at = abrir_app("1111", "Agregar")
    at.selectbox(key="alta_categoria").set_value("Carga Suelta").run()
    textos = {t.label: t for t in at.text_input}
    textos["BL *"].set_value("NUEVO-001")
    textos["Descripción del producto *"].set_value("Repuestos varios")
    textos["Cantidad"].set_value("3 bultos")
    textos["País de origen"].set_value("china")
    [d for d in at.date_input if d.label == "Llegada (ETA)"][0].set_value(HOY() - timedelta(days=2))
    boton(at, "Guardar embarque").click()
    at.run()
    sin_errores(at)
    cs = libro.hoja("Carga Suelta")
    f = fila_de(cs, "NUEVO-001")
    assert cs.valor(f, "Llegada a Puerto (ETA)") == (HOY() - timedelta(days=2)).isoformat()
    assert cs.valor(f, "Actualizado_Por") == "Admin Prueba"
    assert len(filas_con(libro.hoja("Pagos"), "NUEVO-001")) == 1, "el alta debe reflejarse una sola vez en Pagos"

    # Confirmar llegada desde el tablero
    ir(at, "Dashboard")
    at.session_state["categoria_activa"] = "Carga Suelta"
    at.run()
    [b for b in at.button if str(b.key or "").startswith("si_llego_") and "nuevo_001" in b.key][0].click()
    at.run()
    sin_errores(at)
    assert cs.valor(fila_de(cs, "NUEVO-001"), "¿Llegó? SI/NO") == "SI"

    # Declaración con fecha propia, junto al botón azul
    ver_puerto(at)
    clave = [d.key for d in at.date_input if d.key and d.key.startswith("fdecl_") and "nuevo_001" in d.key][0]
    at.date_input(key=clave).set_value(HOY() - timedelta(days=1))
    [b for b in at.button if "Confirmar declaración" in str(b.label)
     and "nuevo_001" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    sin_errores(at)
    assert cs.valor(fila_de(cs, "NUEVO-001"), "Fecha_Declaracion") == (HOY() - timedelta(days=1)).isoformat()

    # Recepción en almacén: archiva
    ver_puerto(at)
    [b for b in at.button if "Confirmar recepción" in str(b.label)
     and "nuevo_001" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    sin_errores(at)
    assert not filas_con(cs, "NUEVO-001"), "al archivar sale de su categoría"
    rec = libro.hoja("Recibido (Mes)")
    fr = fila_de(rec, "NUEVO-001")
    assert rec.valor(fr, "Fecha_Almacen") == HOY().isoformat()
    assert rec.valor(fr, "Fecha_Llegada_Puerto") == (HOY() - timedelta(days=2)).isoformat()
    assert rec.valor(fr, "Categoria_Origen") == "Carga Suelta"
    assert len(filas_con(rec, "NUEVO-001")) == 1

    # Reversa desde el Histórico
    ir(at, "Histórico")
    sin_errores(at)
    # v5.59: la flecha de la fila abre la franja de confirmación; ahí se revierte
    [x for x in at.button if (x.key or "").startswith("hrev_") and "nuevo_001" in x.key][0].click().run()
    sin_errores(at)
    assert any("Revertir la recepción de NUEVO-001" in m.value for m in at.markdown)
    at.button(key="btn_revertir").click()
    at.run()
    sin_errores(at)
    assert not filas_con(rec, "NUEVO-001")
    f = fila_de(cs, "NUEVO-001")
    assert cs.valor(f, "¿Llegó? SI/NO") == "SI" and cs.valor(f, "Fecha_Declaracion")


# ----------------------------------------------- correcciones en Puerto/Aeropuerto
def _correccion(at, bl_slug, opcion):
    """Abre «Corregir fechas» del embarque y elige una opción."""
    r = [r for r in at.radio if r.label == "¿Qué quieres corregir?" and bl_slug in r.key][0]
    at.session_state[r.key] = opcion
    at.run()


def test_corregir_fecha_de_llegada_y_declaracion(libros):
    m = libros.LIBRO.hoja("Montacargas")
    at = ver_puerto(abrir_app("1111"))
    _correccion(at, "mon_decl", "declaracion")
    d = [d for d in at.date_input if d.key and d.key.startswith("fdc_") and "mon_decl" in d.key][0]
    d.set_value(HOY() - timedelta(days=6)).run()
    [b for b in at.button if b.key and b.key.startswith("fdc_btn_") and "mon_decl" in b.key][0].click()
    at.run()
    sin_errores(at)
    assert m.valor(7, "Fecha_Declaracion") == (HOY() - timedelta(days=6)).isoformat()

    ver_puerto(at)
    _correccion(at, "mon_decl", "llegada")
    d = [d for d in at.date_input if d.key and d.key.startswith("fll_") and "mon_decl" in d.key][0]
    d.set_value(HOY() - timedelta(days=7)).run()
    [b for b in at.button if b.key and b.key.startswith("fll_btn_") and "mon_decl" in b.key][0].click()
    at.run()
    sin_errores(at)
    assert m.valor(7, "Llegada a Puerto (ETA)") == (HOY() - timedelta(days=7)).isoformat()
    assert m.valor(7, "¿Llegó? SI/NO") == "Sí", "corregir la llegada no toca la confirmación"


def test_llegada_posterior_a_declaracion_se_rechaza(libros):
    m = libros.LIBRO.hoja("Montacargas")
    antes = m.valor(7, "Llegada a Puerto (ETA)")
    at = ver_puerto(abrir_app("1111"))
    _correccion(at, "mon_decl", "llegada")
    d = [d for d in at.date_input if d.key and d.key.startswith("fll_") and "mon_decl" in d.key][0]
    d.set_value(HOY() - timedelta(days=1)).run()
    [b for b in at.button if b.key and b.key.startswith("fll_btn_") and "mon_decl" in b.key][0].click()
    at.run()
    assert any("después de la declaración" in e.value for e in at.error)
    assert m.valor(7, "Llegada a Puerto (ETA)") == antes


def test_quitar_declaracion_conserva_la_llegada(libros):
    m = libros.LIBRO.hoja("Montacargas")
    at = ver_puerto(abrir_app("1111"))
    _correccion(at, "mon_decl", "quitar_decl")
    [b for b in at.button if b.key and b.key.startswith("qd_btn_") and "mon_decl" in b.key][0].click()
    at.run()
    sin_errores(at)
    assert m.valor(7, "Fecha_Declaracion") == ""
    assert sio.es_llego_si(m.valor(7, "¿Llegó? SI/NO"))


def test_deshacer_llegada_devuelve_a_transito(libros):
    m = libros.LIBRO.hoja("Montacargas")
    at = ver_puerto(abrir_app("1111"))
    _correccion(at, "mon_decl", "no_llego")
    [b for b in at.button if b.key and b.key.startswith("undo_") and "mon_decl" in b.key][0].click()
    at.run()
    sin_errores(at)
    assert m.valor(7, "¿Llegó? SI/NO") == "NO" and m.valor(7, "Fecha_Declaracion") == ""


def test_declaracion_futura_se_rechaza(libros):
    cs = libros.LIBRO.hoja("Carga Suelta")
    at = ver_puerto(abrir_app("1111"))
    clave = [d.key for d in at.date_input if d.key and d.key.startswith("fdecl_") and "rsvkhh" in d.key][0]
    at.date_input(key=clave).set_value(HOY() + timedelta(days=3))
    [b for b in at.button if "Confirmar declaración" in str(b.label) and "rsvkhh" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    assert any("futura" in e.value for e in at.error)
    assert cs.valor(2, "Fecha_Declaracion") == ""


def test_venta_cif_archiva_sin_fecha_de_almacen(libros):
    libro = libros.LIBRO
    at = ver_puerto(abrir_app("1111"))
    r = [r for r in at.selectbox if r.label == "Destino" and "mon_decl" in r.key][0]
    r.set_value("Venta CIF")
    [b for b in at.button if "Confirmar recepción" in str(b.label)
     and "mon_decl" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    sin_errores(at)
    rec = libro.hoja("Recibido (Mes)")
    f = fila_de(rec, "MON-DECL")
    assert rec.valor(f, "Tipo_Recepcion") == "Venta CIF" and rec.valor(f, "Fecha_Almacen") == ""
    assert not filas_con(libro.hoja("Montacargas"), "MON-DECL")


def test_pantalla_vieja_no_pisa_el_cambio_de_otra_persona(libros):
    """Otra persona toca la fila después de que esta pantalla la leyó: la acción se niega."""
    cs = libros.LIBRO.hoja("Carga Suelta")
    at = ver_puerto(abrir_app("1111"))
    cs.celdas[(2, cs.columna("Fecha_Actualización"))] = "2026-11-16 23:59:59"
    cs.celdas[(2, cs.columna("Actualizado_Por"))] = "Arelys"
    [b for b in at.button if "Confirmar declaración" in str(b.label) and "rsvkhh" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    assert any("Arelys modificó" in e.value for e in at.error)
    assert cs.valor(2, "Fecha_Declaracion") == ""
    _correccion(at, "rsvkhh", "no_llego")
    [b for b in at.button if b.key and b.key.startswith("undo_") and "rsvkhh" in b.key][0].click()
    at.run()
    assert any("Arelys modificó" in e.value for e in at.error)
    assert cs.valor(2, "¿Llegó? SI/NO") == "SI"


# ------------------------------------------------------------------- editar
def test_editar_solo_toca_las_celdas_editadas(libros):
    m = libros.LIBRO.hoja("Montacargas")
    c_dias = m.columna("Dias en puerto")
    m.celdas[(2, c_dias)] = "=HOY()-E2"          # fórmula puesta a mano en el Sheet
    m.formato(2, c_dias, "-20")
    otras = {k: v for k, v in m.celdas.items() if k[0] != 2}
    at = abrir_app("1111", "Editar")
    [t for t in at.text_input if t.label == "Cantidad"][0].set_value("7 unidades")
    boton(at, "Guardar cambios").click()
    at.run()
    sin_errores(at)
    assert not at.error
    assert m.valor(2, "Cantidad") == "7 unidades"
    assert m.real(2, c_dias) == "=HOY()-E2", "la fórmula de una columna no editada debe sobrevivir"
    assert {k: v for k, v in m.celdas.items() if k[0] != 2} == otras, "ninguna otra fila cambia"
    assert m.valor(2, "Actualizado_Por") == "Admin Prueba"


def test_eta_futuro_en_embarque_confirmado_se_rechaza(libros):
    m = libros.LIBRO.hoja("Montacargas")
    at = abrir_app("1111", "Editar")
    sel = at.selectbox(key="sel_editar")
    sel.set_value([o for o in sel.options if o.startswith("MON-PUERTO")][0]).run()
    [d for d in at.date_input if d.label == "Llegada (ETA)"][0].set_value(HOY() + timedelta(days=5))
    boton(at, "Guardar cambios").click()
    at.run()
    assert any("fecha futura" in e.value for e in at.error)
    assert m.valor(6, "Llegada a Puerto (ETA)") == (HOY() - timedelta(days=4)).isoformat()


def test_eliminar_pide_confirmacion(libros):
    libro = libros.LIBRO
    at = abrir_app("1111")
    at.session_state["categoria_activa"] = "Generadores"
    at.run()
    [b for b in at.button if b.key and b.key.startswith("del_")][0].click()
    at.run()
    assert filas_con(libro.hoja("Generadores"), "GEN-1"), "el primer clic no borra"
    at.button(key="si_del_Generadores").click()
    at.run()
    sin_errores(at)
    assert not filas_con(libro.hoja("Generadores"), "GEN-1")


# --------------------------------------------------------------------- pagos
def test_pagos_guardar_conceptos_no_altera_otras_celdas(libros):
    p = libros.LIBRO.hoja("Pagos")
    f = fila_de(p, "MON-PUERTO")
    c_sm, c_dph = p.columna("Fecha_SinMora"), p.columna("DPH")
    p.celdas[(f, c_sm)] = 46350                   # fecha real del Sheet (calendario)
    p.formato(f, c_sm, HOY().strftime("%d/%m/%Y"))
    at = abrir_app("1111", "Estatus de Pago")
    sin_errores(at)
    at.selectbox(key="pago_categoria_sel").set_value("Montacargas").run()
    sel = at.selectbox(key="pago_expediente_sel")
    sel.select_index(next(i for i, o in enumerate(sel.options) if "MON-PUERTO" in str(o))).run()
    emp = [s for s in at.selectbox if s.key and s.key.startswith("pago_empresa_sel_MON-PUERTO")][0]
    emp.set_value("Antillana Comercial").run()
    n = [x for x in at.number_input if x.key and x.key.startswith("pago_monto_DPH_MON-PUERTO")][0]
    n.set_value(400.0).run()
    at.button(key="btn_guardar_conceptos").click()
    at.run()
    sin_errores(at)
    assert not at.error
    assert p.real(f, c_dph) == 400.0
    assert p.valor(f, "Empresa") == "Antillana Comercial"
    assert p.real(f, c_sm) == 46350, "una celda que el formulario no toca conserva su valor real"
    assert p.valor(f, "Prioridad") == "1"


def test_pagos_fecha_saludable_pago_realizado_estado_y_prioridad(libros):
    p = libros.LIBRO.hoja("Pagos")
    at = abrir_app("1111", "Estatus de Pago")
    f = fila_de(p, "MON-DECL")

    at.selectbox(key="sel_bl_sin_mora").set_value("MON-DECL").run()
    at.date_input(key="fecha_sin_mora_MON-DECL").set_value(HOY() + timedelta(days=4)).run()
    at.button(key="btn_sin_mora").click()
    at.run()
    sin_errores(at)
    assert p.valor(f, "Fecha_SinMora") == (HOY() + timedelta(days=4)).isoformat()

    at.selectbox(key="sel_bl_prioridad").set_value("MON-DECL").run()
    [x for x in at.number_input if x.key and x.key.startswith("num_prio_MON-DECL")][0].set_value(9).run()
    at.button(key="btn_prioridad").click()
    at.run()
    sin_errores(at)
    assert p.valor(f, "Prioridad") == 9

    at.selectbox(key="sel_bl_pago_real").set_value("MON-DECL").run()
    [x for x in at.number_input if x.key and x.key.startswith("extra_dop_pago_real_MON-DECL")][0].set_value(1500.0).run()
    at.button(key="btn_pago_real").click()
    at.run()
    sin_errores(at)
    assert p.valor(f, "Fecha_PagoRealizado") == HOY().isoformat()
    assert p.valor(f, "Estado_Pago") == "Pagado" and p.valor(f, "PagoRealizado_DOP") == 1500.0

    # Repetir el pago sin marcar «corregir» no vuelve a escribir (sin doble registro)
    antes = dict(p.celdas)
    at.selectbox(key="sel_bl_pago_real").set_value("MON-DECL").run()
    assert not [b for b in at.button if b.key == "btn_pago_real"], "ya registrado: sin botón hasta marcar corregir"
    assert dict(p.celdas) == antes


def test_pagos_sincroniza_una_sola_vez(libros):
    p = libros.LIBRO.hoja("Pagos")
    at = abrir_app("1111", "Estatus de Pago")
    sin_errores(at)
    col = p.columna("BL")
    bls = [str(p.real(r, col)).lower() for r in range(2, 200) if p.real(r, col)]
    assert len(bls) == len(set(bls)), "ningún BL duplicado tras sincronizar"
    assert "gen-1" in bls and "his-5" in bls
    n = len(bls)
    for _ in range(3):
        ir(at, "Dashboard")
        ir(at, "Estatus de Pago")
    assert len([1 for r in range(2, 200) if p.real(r, col)]) == n


# ---------------------------------------------------------------- taller
def _ir_taller(pin):
    at = abrir_app(pin)
    return ir(at, "Estatus de Pago")


def test_taller_agregar_pagar_y_vaciar(libros):
    t = libros.TALLER.hoja("Repuesto y Taller")
    at = _ir_taller("333333")
    sin_errores(at)
    v = at.session_state["taller_v"] if "taller_v" in at.session_state else 0
    at.selectbox(key=f"tad_{v}_emp").set_value("Tecnicaribe")
    at.text_input(key=f"tad_{v}_prov").set_value("Proveedor Nuevo")
    at.number_input(key=f"tad_{v}_usd").set_value(250.75)
    boton(at, "Agregar").click()
    at.run()
    sin_errores(at)
    assert not at.error, [e.value for e in at.error]
    assert t.real(7, 1) == "TECNICARIBE" and t.real(7, 2) == "Proveedor Nuevo" and t.real(7, 8) == 250.75
    assert t.real(7, 6) == "", "la columna de fórmula DÍAS no se toca"
    assert any("Repuesto y Taller: agregar" in str(v) for v in libros.LIBRO.hoja("Log").celdas.values())

    v = at.session_state["taller_v"]
    at.selectbox(key=f"taller_sel_{v}").set_value(7).run()
    at.button(key=f"tpm_{v}_7").click()
    at.run()
    sin_errores(at)
    assert t.real(7, 7) == (HOY() - sio.EPOCH_SHEETS).days

    v = at.session_state["taller_v"]
    at.selectbox(key=f"taller_sel_{v}").set_value(7).run()
    at.checkbox(key=f"tel_ok_{v}_7").check().run()
    at.button(key=f"tel_{v}_7").click()
    at.run()
    sin_errores(at)
    assert all(t.real(7, c) == "" for c in range(1, 10))


def test_taller_se_niega_si_el_renglon_cambio_en_el_sheet(libros):
    t = libros.TALLER.hoja("Repuesto y Taller")
    at = _ir_taller("1111")
    v = at.session_state["taller_v"] if "taller_v" in at.session_state else 0
    at.selectbox(key=f"taller_sel_{v}").set_value(2).run()
    t.celdas[(2, 8)] = 9999.0                      # alguien cambia el monto directo en el Sheet
    at.button(key=f"tpm_{v}_2").click()
    at.run()
    assert any("cambió en el Sheet" in e.value for e in at.error)
    assert t.real(2, 7) == ""


def test_viewer_en_taller_no_tiene_formularios(libros):
    at = _ir_taller("2222")
    sin_errores(at)
    assert not [b for b in at.button if "Marcar pagado" in str(b.label) or str(b.label) == "Agregar"]


# ------------------------------------------------ taller: abonos (v5.44)
def _con_abonos(libros):
    """Agrega al Sheet falso las columnas ABONADO US (13) y ABONADO RD$ (14).
    Fila 2: US$ 1,500.50. Fila 3: RD$ 85,000 (solicitud hace 10 días)."""
    t = libros.TALLER.hoja("Repuesto y Taller")
    t.celdas[(1, 13)], t.celdas[(1, 14)] = "ABONADO US", "ABONADO RD$"
    t.col_count = 14
    return t


def _v(at):
    return at.session_state["taller_v"] if "taller_v" in at.session_state else 0


def _abonar(at, fila, monto, moneda="DOP", fecha=None):
    v = _v(at)
    at.selectbox(key=f"tbo_sel_{v}").set_value(fila).run()
    at.number_input(key=f"tbo_{moneda}_{v}_{fila}").set_value(monto)
    if fecha:
        at.date_input(key=f"tbo_fec_{v}_{fila}").set_value(fecha)
    at.run()
    at.button(key=f"tbo_ok_{v}_{fila}").click()
    at.run()
    sin_errores(at)
    return at


def _html(at):
    return " ".join(m.value for m in at.markdown)


def test_abono_parcial_se_suma_se_descuenta_y_queda_en_la_bitacora(libros):
    t = _con_abonos(libros)
    at = _abonar(_ir_taller("333333"), 3, 3500.0)
    assert not at.error, [e.value for e in at.error]
    assert t.real(3, 14) == 3500 and t.real(3, 9) == 85000, "el monto original no se reescribe"
    assert t.real(3, 7) == "", "con restante sigue Pendiente"
    html = _html(at)
    assert "Abonado</i><small>RD$ 3,500.00" in html and "Restante</i><small>RD$ 81,500.00" in html
    assert "Monto original</small>RD$ 85,000.00" in html
    assert html.count(">Abono RD$ 3,500.00</small>") == 2 and html.count(">Abono ") == 2, \
        "el abono se ve sin abrir la fila (computadora y teléfono), y solo en la que lo tiene"
    total = next(str(b.label) for b in at.button if str(b.key) == "tbktaller_marino_doble_fijo_total")
    assert "RD\\$ 81,500.00" in total, "Total por pagar suma restantes"
    _abonar(at, 3, 1500.0)
    assert t.real(3, 14) == 5000, "los abonos se acumulan"
    log = [str(x) for x in libros.LIBRO.hoja("Log").celdas.values()]
    assert any("abono del " in x and "restante RD$ 80,000.00" in x for x in log)


def _boton(at, clave):
    return next(b for b in at.button if str(b.key) == clave)


def test_taller_abono_y_pago_desde_la_fila(libros):
    """v6.2: abonar, marcar pagado y editar se hacen en la fila, con las mismas funciones de escritura del pie."""
    t = _con_abonos(libros)
    at = _ir_taller("333333")
    _boton(at, f"tfila_abono_{_v(at)}_3").click().run()
    sin_errores(at)
    v = _v(at)
    at.number_input(key=f"f_tbo_DOP_{v}_3").set_value(3500.0).run()
    at.button(key=f"f_tbo_ok_{v}_3").click().run()
    sin_errores(at)
    assert not at.error, [e.value for e in at.error]
    assert t.real(3, 14) == 3500 and t.real(3, 9) == 85000 and t.real(2, 13) == "", "solo la fila pedida"
    assert not [n for n in at.number_input if str(n.key).startswith("f_tbo_")], "al guardar se cierra el formulario"
    v = _v(at)
    _boton(at, f"tfila_pago_{v}_3").click().run()
    next(b for b in at.button if str(b.key).startswith("f_") and str(b.label) == "Marcar pagado").click().run()
    sin_errores(at)
    assert t.real(3, 7) != "" and t.real(2, 7) == "", "fecha de pago en su fila y en ninguna otra"


def test_taller_en_la_fila_no_escribe_si_la_solicitud_cambio_en_el_sheet(libros):
    t = _con_abonos(libros)
    at = _ir_taller("333333")
    v = _v(at)
    _boton(at, f"tfila_abono_{v}_3").click().run()
    t.celdas[(3, 9)] = 99000                       # otra persona cambia el monto mientras el formulario está abierto
    at.number_input(key=f"f_tbo_DOP_{v}_3").set_value(3500.0).run()
    at.button(key=f"f_tbo_ok_{v}_3").click().run()
    sin_errores(at)
    assert at.error, "avisa que la fila cambió"
    assert t.real(3, 14) == "" and t.real(3, 9) == 99000, "no se escribió nada"


def test_taller_abre_en_pendientes_y_los_contenedores_filtran(libros):
    _con_abonos(libros)
    at = _ir_taller("1111")
    filas = lambda: _html(at).count('"tb-g tb-gR"')
    nombres = [str(b.label).split("\n\n")[0] for b in at.button if str(b.key).startswith("tbktaller_")]
    assert nombres == ["Pendientes", "Promedio de pago", "Pagados", "Total por pagar"]
    assert at.selectbox(key="taller_estatus").value == "Pendiente" and filas() == 3
    _boton(at, "tbktaller_verde_Pagado").click().run()
    sin_errores(at)
    assert at.selectbox(key="taller_estatus").value == "Pagado" and filas() == 2
    assert len(re.findall(r'class="tz-nd [^"]*final[^"]*ic-listo', _html(at))) == 2, "Pagado va en verde en el recorrido"
    _boton(at, "taller_limpiar").click().run()
    assert at.selectbox(key="taller_estatus").value == "Pendiente"
    solo_mira = _ir_taller("2222")
    assert not [b for b in solo_mira.button if str(b.key).startswith("tfila_")], "quien solo mira no ve acciones"


def test_abono_mayor_que_el_restante_o_antes_de_la_solicitud_no_escribe(libros):
    from datetime import timedelta
    t = _con_abonos(libros)
    at = _abonar(_ir_taller("1111"), 3, 85000.01)
    assert any("mayor que el restante" in e.value for e in at.error)
    assert t.real(3, 14) in ("", None) and t.real(3, 7) == ""
    at = _abonar(_ir_taller("1111"), 3, 100.0, fecha=HOY() - timedelta(days=11))
    assert any("anterior a la solicitud" in e.value for e in at.error)
    assert t.real(3, 14) in ("", None)


def test_abono_que_salda_marca_pagado_con_la_fecha_del_abono(libros):
    from datetime import timedelta
    t = _con_abonos(libros)
    t.celdas[(2, 13)] = 500.5
    ayer = HOY() - timedelta(days=1)
    at = _abonar(_ir_taller("333333"), 2, 1000.0, moneda="USD", fecha=ayer)
    assert not at.error, [e.value for e in at.error]
    assert t.real(2, 13) == 1500.5 and t.real(2, 7) == (ayer - sio.EPOCH_SHEETS).days


def test_abono_se_rechaza_si_otro_cambio_el_abonado(libros):
    t = _con_abonos(libros)
    at = _ir_taller("1111")
    v = _v(at)
    at.selectbox(key=f"tbo_sel_{v}").set_value(3).run()
    at.number_input(key=f"tbo_DOP_{v}_3").set_value(100.0).run()
    t.celdas[(3, 14)] = 900.0                    # alguien lo teclea directo en el Sheet
    at.button(key=f"tbo_ok_{v}_3").click()
    at.run()
    assert any("cambió en el Sheet" in e.value for e in at.error)
    assert t.real(3, 14) == 900


def test_quitar_abonos_editar_y_vaciar_respetan_el_abonado(libros):
    t = _con_abonos(libros)
    t.celdas[(3, 14)] = 3500.0
    at = _ir_taller("1111")
    v = _v(at)
    at.selectbox(key=f"taller_sel_{v}").set_value(3).run()
    at.number_input(key=f"ted_{v}_3_dop").set_value(3000.0)
    boton(at, "Guardar cambios").click()
    at.run()
    assert any("no puede ser menor" in e.value for e in at.error)
    assert t.real(3, 9) == 85000
    at.number_input(key=f"ted_{v}_3_dop").set_value(90000.0)
    boton(at, "Guardar cambios").click()
    at.run()
    assert t.real(3, 9) == 90000 and t.real(3, 14) == 3500, "editar no toca el abono"

    v = _v(at)
    at.selectbox(key=f"tbo_sel_{v}").set_value(3).run()
    at.checkbox(key=f"tbo_del_ok_{v}_3").check().run()
    at.button(key=f"tbo_del_{v}_3").click()
    at.run()
    sin_errores(at)
    assert t.real(3, 14) == "" and t.real(3, 9) == 90000

    t.celdas[(3, 14)] = 10.0
    sio.invalidar_caches()                       # editado fuera de la app: ↻ Actualizar
    at = _ir_taller("1111")
    v = _v(at)
    at.selectbox(key=f"taller_sel_{v}").set_value(3).run()
    at.checkbox(key=f"tel_ok_{v}_3").check().run()
    at.button(key=f"tel_{v}_3").click()
    at.run()
    sin_errores(at)
    assert t.real(3, 14) == "", "un renglón vaciado no deja abono para el siguiente"


def test_agregar_no_reutiliza_un_renglon_con_abono(libros):
    t = _con_abonos(libros)
    t.celdas[(7, 14)] = 50.0                     # abono suelto en el primer renglón en blanco
    at = _ir_taller("333333")
    v = _v(at)
    at.selectbox(key=f"tad_{v}_emp").set_value("Tecnicaribe")
    at.text_input(key=f"tad_{v}_prov").set_value("Proveedor Nuevo")
    at.number_input(key=f"tad_{v}_dop").set_value(100.0)
    boton(at, "Agregar").click()
    at.run()
    sin_errores(at)
    assert t.real(8, 2) == "Proveedor Nuevo" and t.real(7, 14) == 50


def test_sin_columnas_de_abono_la_seccion_queda_como_antes(libros):
    at = _ir_taller("1111")
    sin_errores(at)
    html = _html(at)
    assert "RD$ pendiente" in html and "Por pagar</i>" in html
    assert "restante</span>" not in html and "Restante</i>" not in html and "Abonado</i>" not in html
    assert not [s for s in at.selectbox if str(s.key).startswith("tbo_")]
    assert not [b for b in at.button if str(b.label) == "Registrar abono"]


def test_viewer_ve_el_restante_pero_no_puede_abonar(libros):
    t = _con_abonos(libros)
    t.celdas[(3, 14)] = 3500.0
    at = _ir_taller("2222")
    sin_errores(at)
    assert "RD$ 81,500.00" in _html(at)
    assert not [b for b in at.button if str(b.label) in ("Registrar abono", "Borrar abonos")]


# ----------------------------------------------------------- fallos de Google
def test_fallo_de_lectura_muestra_mensaje_y_no_traza(libros):
    import fake_gspread
    libros.LIBRO.values_batch_get = lambda *a, **k: (_ for _ in ()).throw(fake_gspread.api_error(403))
    at = abrir_app("1111")
    sin_errores(at)
    assert any("Google Sheets no respondió" in e.value for e in at.error)
    at2 = abrir_app("2222")
    sin_errores(at2)
    assert any("No se pudieron leer" in e.value for e in at2.error)


def test_fallo_de_escritura_se_convierte_en_mensaje(libros):
    libro = libros.LIBRO
    at = ver_puerto(abrir_app("1111"))
    libro.fallar_en = {libro._ops + 1: 403}
    [b for b in at.button if "Confirmar declaración" in str(b.label) and "rsvkhh" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    sin_errores(at)
    assert any("permisos" in e.value for e in at.error)


def test_cuota_429_se_reintenta_y_termina_bien(libros):
    libro = libros.LIBRO
    at = ver_puerto(abrir_app("1111"))
    libro.fallar_en = {libro._ops + 1: 429, libro._ops + 2: 503}
    [b for b in at.button if "Confirmar declaración" in str(b.label) and "rsvkhh" in str(getattr(b, "form_id", ""))][0].click()
    at.run()
    sin_errores(at)
    assert not at.error
    assert libro.hoja("Carga Suelta").valor(2, "Fecha_Declaracion") == HOY().isoformat()


def test_taller_caido_no_tumba_pagos_de_embarques(libros):
    import fake_gspread
    libros.TALLER.values_get = lambda *a, **k: (_ for _ in ()).throw(fake_gspread.api_error(403))
    at = _ir_taller("1111")
    sin_errores(at)
    assert any("rechazó el acceso" in e.value for e in at.error)
    sin_errores(at)
    assert any("Pendientes por antigüedad" in m.value for m in at.markdown), "Embarques sigue en pie con Taller caído"


# ------------------------------------------------------------- carga masiva
def _excel(filas, columnas):
    import io
    import pandas as pd
    b = io.BytesIO()
    pd.DataFrame(filas, columns=columnas).to_excel(b, index=False)
    return b.getvalue()


def test_carga_masiva_normaliza_y_no_duplica(libros):
    libro = libros.LIBRO
    g = libro.hoja("General")
    cols = ["BL", "Descripcion", "Cantidad", "Pais Origen", "Llegada a Puerto (ETA)", "Via_Transporte", "oc", "Empresa"]
    contenido = _excel([
        ["MAS-1", "Filtros", "10", "usa", (HOY() + timedelta(days=9)).strftime("%d/%m/%Y"), "AEREO", "4500", "tecnicaribe"],
        ["MAS-2", "Aceite", None, None, (HOY() + timedelta(days=12)).isoformat(), None, None, None],
        ["GRL-1", "ya existe", "1", "USA", HOY().isoformat(), "", "", ""],
        ["MAS-1", "repetido en el archivo", "1", "USA", HOY().isoformat(), "", "", ""],
    ], cols)
    at = abrir_app("1111", "Carga masiva")
    at.selectbox(key="masiva_categoria").set_value("General").run()
    at.file_uploader(key="masiva_archivo").upload("lote.xlsx", contenido,
                                                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
    sin_errores(at)
    assert not at.error, [e.value for e in at.error]
    boton(at, "Confirmar carga de 2").click()
    at.run()
    sin_errores(at)
    f1, f2 = fila_de(g, "MAS-1"), fila_de(g, "MAS-2")
    assert g.valor(f1, "Llegada a Puerto (ETA)") == (HOY() + timedelta(days=9)).isoformat()
    assert g.valor(f1, "Via_Transporte") == "Aéreo" and g.valor(f2, "Via_Transporte") == "Marítimo"
    assert g.valor(f1, "Empresa") == "Tecnicaribe" and g.valor(f1, "OC") == "4500"
    assert g.valor(f1, "Pais_Origen") == "usa", "'Pais Origen' del Excel vale por Pais_Origen"
    assert g.valor(f2, "Cantidad") == "", "celda vacía de Excel = vacío, no 'nan'"
    assert len(filas_con(g, "GRL-1")) == 1 and len(filas_con(g, "MAS-1")) == 1
    p = libro.hoja("Pagos")
    assert len(filas_con(p, "MAS-1")) == 1 and p.valor(fila_de(p, "MAS-1"), "Empresa") == "Tecnicaribe"


def test_carga_masiva_con_eta_ilegible_no_escribe_nada(libros):
    antes = escrituras_fuera_de_log(libros.LIBRO)
    cols = ["BL", "Descripcion", "Cantidad", "Pais_Origen", "Llegada a Puerto (ETA)"]
    at = abrir_app("1111", "Carga masiva")
    at.file_uploader(key="masiva_archivo").upload("lote.xlsx", _excel([["X-1", "a", "1", "USA", "pronto"]], cols),
                                                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
    sin_errores(at)
    assert any("no se pudieron interpretar" in e.value for e in at.error)
    assert escrituras_fuera_de_log(libros.LIBRO) == antes


# ------------------------------------- datos sucios: ninguna pantalla se cae
SUCIOS = ["", " ", "nan", "None", "N/A", "-", "SI", "sí", "NO", "0", "-5", "1.5", "31/02/2026", "2026-13-40", "ayer",
          "46350", "1,200,000.50", "1.200.000", "RD$ 5", "=1+1", "<script>x</script>", "Aéreo", "AEREO", "Pagado",
          "pendiente", "ADUANAS, FLETE", "ADUANA", "Venta CIF", "Enviado al Cliente", "Tecnicaribe", "otra empresa",
          "á" * 300, "12/11/2026", "2026-11-12", "2019-01-01", "2031-05-05", "5 de enero 2026", "'", "%", "$", "\n"]


@pytest.mark.parametrize("semilla", range(int(__import__("os").environ.get("SEMILLAS", 12))))
def test_con_datos_sucios_ninguna_seccion_se_cae(libros, semilla):
    import random
    from fake_gspread import FakeSpreadsheet
    import datos
    rnd = random.Random(semilla)
    base = datos.libro_principal()
    hojas = {}
    for h in base.hojas:
        m = h.matriz()
        cab = m[0]
        filas = []
        for _ in range(rnd.randint(0, 14)):
            fila = [rnd.choice(SUCIOS + [datos.d(rnd.randint(-400, 60))] * 8) if rnd.random() < 0.8 else "" for _ in cab]
            if "BL" in cab and rnd.random() < 0.85:
                fila[cab.index("BL")] = rnd.choice(["A-1", "a-1", "B-2", "C-3", "D-4", " E-5 "])
            filas.append(fila)
        if rnd.random() < 0.3 and len(cab) > 3:
            cab = cab[:rnd.randint(2, len(cab))]            # a la pestaña le faltan columnas
        hojas[h.title] = [cab] + m[1:] * rnd.randint(0, 1) + filas
    if rnd.random() < 0.3:
        hojas.pop(rnd.choice(["Pagos", "Log", "Recibido (Mes)", "Consolidados"]))
    libros.LIBRO = FakeSpreadsheet(hojas)
    t = libros.TALLER.hoja("Repuesto y Taller")
    for r in range(2, 9):
        for c in range(1, 10):
            if rnd.random() < 0.6:
                t.celdas[(r, c)] = rnd.choice(SUCIOS + [46300, 46350.5, -1, 0, 1e12, True])

    for pin, secciones in (("1111", ADMIN), ("2222", VIEWER)):
        at = abrir_app(pin)
        sin_errores(at)
        for s in secciones:
            ir(at, s)
            sin_errores(at)
        ir(at, "Dashboard")
        for cat in list(at.segmented_control(key="categoria_activa").options):
            at.session_state["categoria_activa"] = cat.rsplit(" · ", 1)[0]
            at.run()
            sin_errores(at)
            ir(at, "Estatus de Pago")
        sin_errores(at)


# ---------------- «Acciones sobre un embarque»: sin botón de archivar sin salida
def test_acciones_indica_donde_se_pasa_a_almacen(libros):
    """Las categorías solo listan embarques en tránsito: ahí no se puede archivar,
    así que no hay botón; se indica dónde se hace."""
    antes = escrituras_fuera_de_log(libros.LIBRO)
    at = abrir_app("1111")
    at.session_state["categoria_activa"] = "Montacargas"
    at.run()
    sel = [s for s in at.selectbox if s.key and s.key.startswith("sel_accion_")][0]
    for opcion in sel.options:
        sel.set_value(opcion).run()
        sin_errores(at)
        assert not [b for b in at.button if "recibido" in str(b.label).lower() or "almacén" in str(b.label)]
        assert any("Puerto/Aeropuerto · Estatus" in c.value for c in at.caption)
    assert escrituras_fuera_de_log(libros.LIBRO) == antes


def test_chips_y_textos_dicen_declaracion(libros):
    at = ver_puerto(abrir_app("1111"))
    html = " ".join(m.value for m in at.markdown)
    assert "Recepción/declaración" not in html and "Recepción y declaración" not in html
    assert "Declaración <b>" in html


# ------------------------------------- editar: el selector no salta a otro
@pytest.mark.parametrize("campo,valor", [("Descripción", "Descripción totalmente nueva"), ("BL", "MON-PUERTO-B")])
def test_editar_se_queda_en_el_mismo_embarque(libros, campo, valor):
    at = abrir_app("1111", "Editar")
    sel = at.selectbox(key="sel_editar")
    sel.set_value(next(o for o in sel.options if o.startswith("MON-PUERTO"))).run()
    [t for t in at.text_input if t.label == campo][0].set_value(valor)
    boton(at, "Guardar cambios").click()
    at.run()
    sin_errores(at)
    assert not at.error, [e.value for e in at.error]
    actual = at.selectbox(key="sel_editar").value
    assert valor in actual, f"tras guardar, el selector quedó en {actual!r}"
    m = libros.LIBRO.hoja("Montacargas")
    assert valor in (m.valor(6, "Descripcion"), m.valor(6, "BL"))


# ----------------------------------------------------------------- analítica
def _html_analitica(at):
    return " ".join(m.value for m in at.markdown)


def _abrir_analitica(libros):
    import datos
    libros.LIBRO = datos.libro_analitica()
    at = abrir_app("2222", "Analítica")
    sin_errores(at)
    return at


def _recibidos_an(at):
    return int(re.search(r'class="an-nu"><div><b>(\d+)</b>', _html_analitica(at)).group(1))


def _toque_an(at, clave):
    return [g for g in at.segmented_control if (g.key or "") == f"tbtoque_an_{clave}"][0]


def test_analitica_dibuja_todas_sus_partes(libros):
    at = _abrir_analitica(libros)
    assert not at.get("plotly_chart"), "v6.0: dibujo propio, el teléfono no descarga Plotly"
    html = _html_analitica(at)
    for texto in ("de puerto a almacén", "en puerto ahora", "15 días o más", "Cuánto tarda una carga, del origen a nuestro almacén"):
        assert texto in html, texto
    assert html.count('class="an-f ') >= 3 and html.count('class="an-e ') == 3 and "Hasta el pago" not in html
    assert [s.label for s in at.selectbox if (s.key or "").startswith("an_f_")] == \
        ["Empresa", "Recibidos en", "País de origen", "Mercancía", "Vía"]


def test_analitica_no_muestra_montos(libros):
    # De Pagos sale la fecha en que se pagó, ningún monto (DECISIONS #81).
    html = _html_analitica(_abrir_analitica(libros))
    assert "RD$" not in html and "US$" not in html


def test_analitica_un_mes_elegido_se_compara_con_el_anterior(libros):
    at = _abrir_analitica(libros)
    at.selectbox(key="an_f_per").set_value(at.selectbox(key="an_f_per").options[-4]).run()
    sin_errores(at)
    assert re.search(r"<small>\d+ en [a-z]+</small>", _html_analitica(at))


@pytest.mark.parametrize("clave,filtro", [("pais", "an_f_pais"), ("emp", "an_f_emp")])
def test_analitica_tocar_un_pais_o_una_empresa_filtra_todo(libros, clave, filtro):
    at = _abrir_analitica(libros)
    total, opciones = _recibidos_an(at), [str(o).rsplit(": ", 1)[0] for o in _toque_an(at, clave).options]
    _toque_an(at, clave).set_value(opciones[0]).run()
    sin_errores(at)
    assert at.session_state[filtro] == opciones[0] and 0 < _recibidos_an(at) < total
    assert [str(o).rsplit(": ", 1)[0] for o in _toque_an(at, clave).options] == opciones, "las demás siguen a la vista"
    if clave == "pais":
        html = _html_analitica(at)
        assert html.count('class="an-d"') == 1 and "Declarar" in html, "se abre el tiempo en puerto del país"
    at.button(key="an_limpiar_todo").click().run()
    sin_errores(at)
    assert _recibidos_an(at) == total and at.session_state[f"tbtoque_an_{clave}"] is None


def test_analitica_volver_a_tocar_lo_elegido_quita_el_filtro(monkeypatch):
    # AppTest no sabe deseleccionar: se prueba lo que corre cuando el control se queda sin nada marcado.
    import analitica as an
    from types import SimpleNamespace
    estado = {"an_f_pais": "China", "tbtoque_an_pais": None}
    monkeypatch.setattr(an, "st", SimpleNamespace(session_state=estado))
    an._fijar_opcion("an_f_pais", "an_pais")
    assert estado["an_f_pais"] == an.FILTROS["an_f_pais"]


def test_analitica_un_mes_sin_nada_no_tumba_la_pantalla(libros):
    at = abrir_app("2222", "Analítica")
    for mes in at.selectbox(key="an_f_per").options:
        at.selectbox(key="an_f_per").set_value(mes).run()
        sin_errores(at)
        for via in at.selectbox(key="an_f_via").options:
            at.selectbox(key="an_f_via").set_value({"Marítimo": sio.VIA_MARITIMA, "Aéreo": sio.VIA_AEREA}.get(via, via)).run()
            sin_errores(at)


def test_analitica_en_puerto_ahora_es_lo_mismo_que_la_vista_de_puerto(libros):
    at = abrir_app("2222")
    puerto = next(str(o) for s in at.segmented_control if s.key == "categoria_activa" for o in s.options if "Puerto" in str(o))
    ir(at, "Analítica")
    assert re.search(r"<b>(\d+)</b>en puerto ahora", _html_analitica(at)).group(1) == puerto.split("·")[-1].strip()


def test_analitica_el_primero_de_enero_no_amanece_vacia(libros, monkeypatch):
    # Con el año como período inicial, el cambio de año dejaba la pantalla en cero.
    import datos
    libros.LIBRO = datos.libro_analitica()
    enero = date(HOY().year + 1, 1, 1)
    for modulo in ("analitica", "logica", "sheets_io"):
        monkeypatch.setattr(__import__(modulo), "hoy_rd", lambda: enero)
    at = abrir_app("2222", "Analítica")
    sin_errores(at)
    assert _recibidos_an(at) > 0
    assert str(enero.year - 1) in at.selectbox(key="an_f_per").options


# ------------------------------------------- revisión del 30 nov 2026 (v5.41)
@pytest.mark.parametrize("categoria,empresa", [("Generadores", "Tecnicaribe"), ("Agrícola", "Motor Ibérico"),
                                               ("Montacargas", "Antillana Comercial")])
def test_carga_masiva_en_categoria_de_empresa_fija_llena_la_empresa_en_pagos(libros, categoria, empresa):
    # v5.40: la carga masiva mandaba a Pagos las filas SIN su categoría y la empresa quedaba en blanco
    # (en Pagos, blanco = Antillana Comercial): un generador de Tecnicaribe salía cobrado a Antillana.
    cols = ["BL", "Descripcion", "Cantidad", "Pais_Origen", "Llegada a Puerto (ETA)"]
    contenido = _excel([["MAS-EMP-1", "Equipo", "1", "USA", (HOY() + timedelta(days=9)).isoformat()]], cols)
    at = abrir_app("1111", "Carga masiva")
    at.selectbox(key="masiva_categoria").set_value(categoria).run()
    at.file_uploader(key="masiva_archivo").upload("lote.xlsx", contenido,
                                                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
    boton(at, "Confirmar carga de 1").click()
    at.run()
    sin_errores(at)
    p = libros.LIBRO.hoja("Pagos")
    assert p.valor(fila_de(p, "MAS-EMP-1"), "Empresa") == empresa


def _sustituir_pestana(libro, titulo, nuevo_titulo=None):
    """Lo que pasa en Google cuando alguien borra (nuevo_titulo=None) o renombra una pestaña: el objeto
    Worksheet que la app guardó en memoria conserva el título VIEJO y Google ya no lo reconoce (400)."""
    import copy
    i = next(n for n, h in enumerate(libro.hojas) if h.title == titulo)
    if nuevo_titulo is None:
        libro.hojas.pop(i)
    else:
        nueva = copy.copy(libro.hojas[i])
        nueva.title = nuevo_titulo
        libro.hojas[i] = nueva


@pytest.mark.parametrize("nuevo_titulo", [None, "Agricola"])
def test_pestana_borrada_o_renombrada_no_deja_la_app_caida(libros, nuevo_titulo):
    # v5.40: el índice de pestañas vivía en memoria hasta reiniciar el servidor. Con una pestaña borrada o
    # renombrada en el Sheet, TODA lectura fallaba (400) para todos, ↻ Actualizar no lo arreglaba y el
    # botón «Releer estructura» de Herramientas no se dibujaba (sin datos, la sección termina antes).
    import streamlit as st
    at = abrir_app("1111")
    _sustituir_pestana(libros.LIBRO, "Agrícola", nuevo_titulo)
    st.cache_data.clear()                     # = pasaron los 45 s de caché de lectura
    at.run()
    sin_errores(at)
    assert not at.error, [e.value for e in at.error]
    assert any("Estatus de Cargas" in m.value for m in at.markdown)
    hay_agricola = any("Agrícola" in str(o) for o in at.segmented_control(key="categoria_activa").options)
    assert hay_agricola == (nuevo_titulo is not None)


def test_taller_monto_negativo_en_el_sheet_no_tumba_el_formulario(libros):
    # v5.40: un monto negativo tecleado en el Sheet de Repuesto y Taller (p. ej. una nota de crédito)
    # hacía fallar la pestaña al seleccionar ese renglón para editarlo (campo con mínimo 0).
    t = libros.TALLER.hoja("Repuesto y Taller")
    t.celdas[(2, 8)] = -50.0
    at = _ir_taller("333333")
    v = at.session_state["taller_v"] if "taller_v" in at.session_state else 0
    at.selectbox(key=f"taller_sel_{v}").set_value(2).run()
    sin_errores(at)
    assert at.number_input(key=f"ted_{v}_2_usd").value == -50.0
    boton(at, "Guardar cambios").click()
    at.run()
    sin_errores(at)
    assert any("mayor o igual a 0" in e.value for e in at.error), "guardar lo sigue rechazando, con mensaje"
    assert t.real(2, 8) == -50.0


def test_purgar_sesiones_aguanta_altas_al_mismo_tiempo():
    # v5.40: _purgar_sesiones recorría el diccionario de sesiones mientras otro hilo (otro usuario entrando)
    # lo modificaba: «dictionary changed size during iteration» y la página caía.
    import sys
    import threading
    import time
    import app
    sesiones = app._sesiones_activas()
    sesiones.clear()
    errores, alto = [], threading.Event()

    def purgar():
        while not alto.is_set():
            try:
                app._purgar_sesiones(time.time())
            except RuntimeError as e:
                errores.append(e)
                alto.set()

    def altas():
        i = 0
        while not alto.is_set():
            sesiones[f"t{i}"] = {"expira": time.time() + 60}
            sesiones.pop(f"t{i - 40}", None)
            i += 1

    previo = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        hilos = [threading.Thread(target=purgar), threading.Thread(target=altas)]
        [h.start() for h in hilos]
        time.sleep(1.5)
        alto.set()
        [h.join() for h in hilos]
    finally:
        sys.setswitchinterval(previo)
        sesiones.clear()
    assert not errores, errores[:1]


# ------------------------------------------- v5.42: tarjetas paginadas y bitácora
def _tarjetas_pago(at):
    return sum(m.value.count('<div class="pago-tarjeta">') for m in at.markdown)


def _libro_con_pagos(libros, n):
    import datos
    p = libros.LIBRO.hoja("Pagos")
    p.append_rows([datos._pago(f"PAG-{i:03d}", ADUANAS=str(1000 + i), **({"Prioridad": "1"} if i % 7 == 0 else {}))
                   for i in range(n)])


def test_tarjetas_de_pagos_se_dibujan_de_20_en_20_con_el_mismo_orden(libros):
    _libro_con_pagos(libros, 45)
    at = abrir_app("2222", "Estatus de Pago")
    sin_errores(at)
    total = 45 + 5          # v6.0: abre en Pendiente. 45 nuevos + los 5 pendientes del libro base con montos
    assert _tarjetas_pago(at) == 20
    assert any(f"Mostrando 20 de {total}" in c.value for c in at.caption)
    primeras = [m.value for m in at.markdown if "pago-tarjeta" in m.value]
    boton(at, "Mostrar 20 más").click()
    at.run()
    assert _tarjetas_pago(at) == 40
    boton(at, "Mostrar todos").click()
    at.run()
    sin_errores(at)
    assert _tarjetas_pago(at) == total and not [b for b in at.button if "Mostrar todos" in str(b.label)]
    todas = next(m.value for m in at.markdown if "pago-tarjeta" in m.value)
    assert todas.startswith(primeras[0]), "las primeras 20 son las mismas y en el mismo orden"
    at.session_state["pago_filtro_estado"] = "todos"
    at.run()
    sin_errores(at)
    assert any(f"Mostrando 20 de {total + 2}" in c.value for c in at.caption), "Todos suma los 2 pagados"


def test_cambiar_un_filtro_vuelve_a_la_primera_pagina(libros):
    _libro_con_pagos(libros, 45)
    at = abrir_app("2222", "Estatus de Pago")
    boton(at, "Mostrar todos").click()
    at.run()
    at.selectbox(key="pago_filtro_empresa").set_value("Antillana Comercial").run()
    sin_errores(at)
    assert _tarjetas_pago(at) == 20


def test_bitacora_que_no_se_puede_escribir_se_avisa_al_admin(libros):
    # v5.42: la pestaña Log real estaba protegida (solo el dueño edita) y la bitácora llevaba 4 meses sin
    # guardar nada sin que nadie lo supiera: el fallo se tragaba en silencio.
    import fake_gspread
    log = libros.LIBRO.hoja("Log")
    original = log.append_row
    log.append_row = lambda *a, **k: (_ for _ in ()).throw(fake_gspread.api_error(403))
    at = abrir_app("1111")            # el inicio de sesión intenta escribir en la bitácora
    sin_errores(at)
    assert any("bitácora no se está guardando" in w.value for w in at.warning)
    ir(at, "Herramientas")
    boton(at, "Ver bitácora").click()
    at.run()
    assert any("protegida" in e.value for e in at.error)
    log.append_row = original
    at2 = abrir_app("1111")           # vuelve a escribir bien: el aviso desaparece
    assert not any("bitácora no se está guardando" in w.value for w in at2.warning)


def _log_con_anios(libros, n_viejo=3, n_actual=2):
    log = libros.LIBRO.hoja("Log")
    a = HOY().year
    filas = [[f"{a - 1}-12-{20 + i:02d} 10:00:00", "Dauris", "Edición", f"BL-V{i}", "General", "x"] for i in range(n_viejo)]
    filas += [[f"{a}-01-0{1 + i} 09:00:00", "Dauris", "Edición", f"BL-A{i}", "General", "y"] for i in range(n_actual)]
    log.append_rows(filas)
    return log


def _ver_bitacora(at):
    ir(at, "Herramientas")
    boton(at, "Ver bitácora").click()
    at.run()
    return at


def test_archivar_bitacora_mueve_los_anios_anteriores_sin_perder_nada(libros):
    log = _log_con_anios(libros)
    a = HOY().year
    at = _ver_bitacora(abrir_app("1111"))
    sin_errores(at)
    boton(at, "Archivar años anteriores").click()
    at.run()
    sin_errores(at)
    assert not [e.value for e in at.error if "ETA" not in e.value], "solo el aviso de ETA ilegible del libro de prueba"
    arch = libros.LIBRO.hoja(f"Log {a - 1}")
    assert [r[3] for r in arch.matriz()[1:]] == ["BL-V0", "BL-V1", "BL-V2"]
    assert arch.matriz()[0] == log.matriz()[0], "mismo encabezado"
    vivos = [r[3] for r in log.matriz()[1:]]
    assert not any(b.startswith("BL-V") for b in vivos) and "BL-A0" in vivos and "BL-A1" in vivos
    # se consulta en el selector «Año» y repetir no duplica
    at = _ver_bitacora(at)
    assert str(a - 1) in at.selectbox(key="bitacora_anio").options
    assert not [b for b in at.button if "Archivar años anteriores" in str(b.label)]
    at.selectbox(key="bitacora_anio").set_value(f"Log {a - 1}").run()
    sin_errores(at)
    assert len(arch.matriz()) == 4


def test_archivar_bitacora_con_fallo_al_borrar_no_duplica_al_repetir(libros):
    log = _log_con_anios(libros)
    a = HOY().year
    original = log.delete_rows
    log.delete_rows = lambda *a_, **k: (_ for _ in ()).throw(__import__("fake_gspread").api_error(503))
    at = _ver_bitacora(abrir_app("1111"))
    boton(at, "Archivar años anteriores").click()
    at.run()
    sin_errores(at)
    assert any("No se borró nada" in e.value for e in at.error)
    assert sum(1 for r in log.matriz()[1:] if r[3].startswith("BL-V")) == 3, "Log intacto"
    log.delete_rows = original
    at = _ver_bitacora(at)
    boton(at, "Archivar años anteriores").click()
    at.run()
    sin_errores(at)
    assert [r[3] for r in libros.LIBRO.hoja(f"Log {a - 1}").matriz()[1:]] == ["BL-V0", "BL-V1", "BL-V2"]
    assert not any(r[3].startswith("BL-V") for r in log.matriz()[1:])


def test_respaldo_incluye_pestanas_de_mas_de_20000_filas(libros, monkeypatch):
    # v5.41 y antes: el respaldo leía A1:AZ20000 y cortaba en silencio una pestaña más larga.
    import io
    import openpyxl
    import vistas_admin
    import estado_prueba
    log = libros.LIBRO.hoja("Log")
    log.append_rows([["2026-01-01 00:00:00", "x", "Inicio de sesión", "", "", str(i)] for i in range(20_005)])
    estado_prueba.LIBRO = libros.LIBRO
    monkeypatch.setattr(vistas_admin, "get_spreadsheet", lambda: estado_prueba.LIBRO)
    contenido, error, _ = vistas_admin.respaldo_completo()
    assert not error
    wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True)
    assert wb["Log"].max_row == 20_006


# ------------------------------------------- v5.63 (revisión del 21 dic 2026)
def test_doble_clic_al_guardar_no_repite_ni_dice_que_fallo(libros, monkeypatch):
    # v5.62: un segundo clic durante el guardado corría la misma acción en paralelo y dejaba «El BL ya no está…».
    import threading
    import time
    import types
    monkeypatch.setattr(sio, "_contexto_sesion", lambda: types.SimpleNamespace(
        session_id="s1", session_state=types.SimpleNamespace(filtered_state={"usuario": "Dauris"})))
    monkeypatch.setattr(sio, "get_spreadsheet", lambda: libros.LIBRO)
    m, rec, log = (libros.LIBRO.hoja(h) for h in ("Montacargas", "Recibido (Mes)", "Log"))
    borrar, salidas = m.delete_rows, []
    m.delete_rows = lambda *a: (time.sleep(0.3), borrar(*a))[1]

    def clic():
        r = sio.marcar_como_recibido("MON-DECL", "Montacargas", fila_sugerida=7, fecha_almacen=HOY())
        sio.registrar_log("Recibido", "MON-DECL", "Montacargas")
        salidas.append(r)
    n = len(log.matriz())
    hilos = [threading.Thread(target=clic) for _ in range(2)]
    hilos[0].start()
    time.sleep(0.1)
    hilos[1].start()
    [h.join() for h in hilos]
    assert [r[0] for r in salidas] == [True, True], salidas
    assert len(filas_con(rec, "MON-DECL")) == 1 and not filas_con(m, "MON-DECL")
    assert len(log.matriz()) == n + 1 and log.matriz()[-1][1] == "Dauris", "una sola línea en la bitácora"


def test_se_pueden_confirmar_mas_de_12_llegadas_pendientes(libros):
    from datos import d
    hoja = libros.LIBRO.hoja("Generadores")
    hoja.append_rows([[f"GEN-V{i:02d}", "Generador", "1", "India", d(-3 - i), "", "", "Marítimo", "", "", ""] for i in range(15)])
    at = abrir_app("1111")
    at.segmented_control(key="categoria_activa").set_value("Generadores").run()
    vistos = []
    while True:                       # v6.0: la franja muestra uno a la vez y «›» pasa al siguiente
        vistos.append(boton(at, "Sí, llegó").key)
        siguiente = [b for b in at.button if (b.key or "").startswith("franja_sig_")][0]
        if siguiente.disabled:
            break
        siguiente.click().run()
        sin_errores(at)
    assert len(vistos) == len(set(vistos)) == 15, "se llega a los 15, sin saltarse ninguno"


def test_taller_paga_un_renglon_cuya_fecha_se_ve_en_pantalla(libros):
    # La vista entendía «miércoles 14 de octubre de 2026» y al pagarlo se rechazaba por fecha no válida.
    assert sio._fecha_taller("miércoles 14 de octubre de 2026").isoformat() == "2026-10-14"


def test_ningun_selector_queda_en_ingles(libros):
    # Streamlit pone «Choose options» si no se le da un texto; en Analítica (v5.62) se veía así.
    for seccion in ("Analítica", "Estatus de Pago"):
        at = abrir_app("1111", seccion)
        assert all(m.proto.placeholder and "Choose" not in m.proto.placeholder for m in at.multiselect), seccion


def test_limpiar_vuelve_a_todos_desde_una_categoria_y_desde_puerto(libros):
    # v6.1: la barra de categorías no muestra «Todos»; sin esto no habría cómo volver al total en computadora.
    at = abrir_app("1111")
    ir(at, "Dashboard")
    limpiar = lambda: next(b for b in at.button if b.label == "Limpiar").click().run()   # noqa: E731
    for categoria in ("Generadores", "Puerto/Aeropuerto · Estatus"):
        at.segmented_control(key="categoria_activa").set_value(categoria).run()
        assert at.session_state["categoria_activa"] == categoria
        limpiar()
        assert at.session_state["categoria_activa"] == "Todos", categoria
        assert not at.exception


def test_ruta_de_pagos_pagado_en_verde_solo_si_se_pago():
    import pagos
    r = {"ADUANAS": "100", "ConceptosPagados": ["ADUANAS"], "FechaPagoRealParsed": date(2026, 12, 20)}
    assert "final" in pagos._html_ruta_conceptos(r, True) and "20 dic 2026" in pagos._html_ruta_conceptos(r, True)
    assert "final" not in pagos._html_ruta_conceptos(r, False), "con todo cotejado pero sin pagar no va en verde"
    # «Pagado» caía solo a un segundo renglón cuando el expediente tenía seis conceptos.
    todos = {c: "100" for c in pagos.CONCEPTOS_PAGO}
    renglones = pagos._html_ruta_conceptos({**r, **todos}, True).split('class="tz-ruta libre"')[1:]
    assert all(x.count("tz-nx") > 2 for x in renglones)


def test_contenedores_de_pagos_en_el_orden_pedido(libros):
    at = abrir_app("1111")
    ir(at, "Estatus de Pago")
    titulos = [b.label.split("\n")[0] for b in at.button if "\n\n" in b.label]
    assert titulos[:4] == ["Pendientes", "Promedio de pago", "Pagados", "Total por pagar"]


# ------------------------------------------------ v6.3: recibidas dentro de Tránsito, filtros sin cantidades
def _md(at):
    return " ".join(m.value for m in at.markdown)


def _recibir_este_mes(libros, n=2):
    """Pone en el mes en curso la fecha de recibido de las `n` primeras filas del archivo. Devuelve sus BL."""
    hoja = next(h for h in libros.LIBRO.hojas if h.title.startswith("Recibido"))
    cab = {v: c for (f, c), v in hoja.celdas.items() if f == 1}
    for f in range(2, 2 + n):
        hoja.celdas[(f, cab["Fecha_Recibido"])] = sio.hoy_rd().isoformat()
    return [str(hoja.celdas[(f, cab["BL"])]) for f in range(2, 2 + n)]


def _tocar(at, inicio, fin):
    next(b for b in at.button if str(b.key).startswith(inicio) and str(b.key).endswith(fin)).click().run()
    sin_errores(at)


def test_recibidas_se_ven_en_transito_sin_salir_de_la_pantalla(libros):
    bls = _recibir_este_mes(libros)
    antes = {h.title: dict(h.celdas) for h in libros.LIBRO.hojas if h.title != "Log"}
    at = abrir_app("2222")
    numero = int(next(str(b.label) for b in at.button if str(b.label).startswith("Recibidas")).split("\n\n")[1])
    assert numero >= len(bls)
    _tocar(at, "tbk", "_Recibidas")
    assert at.session_state["seccion_actual"] == "Dashboard", "antes saltaba al Histórico"
    html = _md(at)
    assert html.count('"tb-g tb-gH"') == numero and all(bl in html for bl in bls), "una fila por cada recibida que se contó"
    assert "Marítimo:" not in html, "la gráfica es de lo que viene, no de lo recibido"
    _tocar(at, "tbk", "_Recibidas")
    assert '"tb-g tb-gT"' in _md(at) and '"tb-g tb-gH"' not in _md(at), "el segundo toque vuelve a lo que viene"
    _tocar(at, "tbk", "_Recibidas")
    _tocar(at, "ir_historico_", "")
    assert at.session_state["seccion_actual"] == "Histórico"
    assert {h.title: dict(h.celdas) for h in libros.LIBRO.hojas if h.title != "Log"} == antes, "solo consulta"


def test_recibidas_para_compras_sigue_siendo_solo_un_numero(libros):
    """Ese rol no ve el Histórico ni los pagos, y la lista de recibidas trae impuestos y liquidación."""
    _recibir_este_mes(libros)
    at = abrir_app("444444", ordenes=True)
    _tocar(at, "tbk", "_Recibidas")
    assert at.session_state["seccion_actual"] == "Dashboard" and '"tb-g tb-gH"' not in _md(at)


def test_transito_dice_cuantos_vienen_por_mar_y_por_aire(libros):
    at = abrir_app("2222")
    html = _md(at)
    mar, aire = (int(re.search(rf'{v}: <b class="tb-n">(\d+)</b>', html)[1]) for v in ("Marítimo", "Aéreo"))
    total = int(next(str(b.label) for b in at.button if str(b.label).startswith("En tránsito")).split("\n\n")[1])
    assert aire > 0 and mar + aire == total


def test_filtros_sin_cantidades_y_con_borde_solo_el_que_esta_puesto(libros):
    at = abrir_app("2222")
    filtro = lambda t: next(s for s in at.selectbox if s.label == t)   # noqa: E731
    for t in ("País de origen", "Llegada por mes", "Empresa"):
        assert not [o for o in filtro(t).options if re.search(r", \d+$", o)], t
    borde = lambda: re.findall(r'> \.st-key-([\w-]+)\{box-shadow', _md(at))   # noqa: E731
    assert borde() == []
    filtro("País de origen").set_value(filtro("País de origen").options[1]).run()
    sin_errores(at)
    assert [b.split("_")[0] for b in borde()] == ["pais"]
    next(b for b in at.button if str(b.key) == "limpiar_Todos").click().run()
    assert borde() == []
    ir(at, "Histórico")
    assert not [o for o in filtro("País").options if re.search(r", \d+$", o)]


# ------------------------------------------------ v6.4: marcador de los contenedores, prioridad y Pendiente de entrada
def _marcados(at, clave):
    """Los contenedores de `clave` que llevan el borde de seleccionado."""
    slug = sio._slug_css(clave) if clave == "Todos" else clave
    return re.findall(rf"\.st-key-tbk_{slug} \.st-key-tbk{slug}_([\w-]+) button\{{opacity:1;box-shadow", _md(at))


def test_el_contenedor_vigente_va_marcado_en_todas_las_pantallas(libros):
    at = abrir_app("2222", ordenes=True)
    assert _marcados(at, "Todos") == ["teal_Todos"]
    assert "opacity:.8" not in _md(at), "la vista con la que abre no apaga a los demás"
    _tocar(at, f"tbk{sio._slug_css('Todos')}_", "rojo_Retrasado")
    assert _marcados(at, "Todos") == ["rojo_Retrasado"] and "opacity:.8" in _md(at)
    ir(at, "Estatus de Pago")
    assert _marcados(at, "pagos") == ["azul_abiertos"] and _marcados(at, "taller") == ["azul_Pendiente"]
    ir(at, "Histórico")
    assert _marcados(at, "hist") == ["teal_todos"]
    ir(at, "Órdenes de compra")
    assert _marcados(at, "oc_g") == ["marino_todas"]


def test_tocar_pendientes_otra_vez_no_lleva_a_todos(libros):
    at = abrir_app("2222", "Estatus de Pago")
    _tocar(at, "tbkpagos_", "_abiertos")
    assert at.session_state["pago_filtro_estado"] == "abiertos", "antes saltaba a Todos"
    _tocar(at, "tbkpagos_", "_cerrados")
    _tocar(at, "tbkpagos_", "_cerrados")
    assert at.session_state["pago_filtro_estado"] == "abiertos"


def test_estatus_de_pago_abre_en_pendiente_cada_vez_que_se_entra(libros):
    at = _ir_taller("2222")
    at.selectbox(key="taller_estatus").set_value("Todos").run()
    at.selectbox(key="ep_estatus").set_value("Todos").run() if [s for s in at.selectbox if s.key == "ep_estatus"] else None
    at.button(key="refrescar_top").click().run()
    assert at.selectbox(key="taller_estatus").value == "Todos", "↻ Actualizar conserva lo elegido"
    ir(at, "Histórico")
    ir(at, "Estatus de Pago")
    sin_errores(at)
    assert at.selectbox(key="taller_estatus").value == "Pendiente"


def test_taller_la_columna_es_prioridad_tambien_en_todos(libros):
    at = _ir_taller("2222")
    at.selectbox(key="taller_estatus").set_value("Todos").run()
    sin_errores(at)
    html = _md(at)
    cabeza = html[html.index("tb-g tb-enc tb-gR"):].split("</div>")[0]
    assert "Prioridad" in cabeza and "Estado" not in cabeza
    assert 'class="tb-prio uno">1<' in html, "la prioridad 1 va llena"
    pagado = next(f for f in html.split("<details") if "Pagado SA" in f)
    assert 'class="tb-prio">3<' in pagado and re.search(r'tb-verde">Pagado</span><small>en 15 días', pagado), "que ya se pagó se dice junto a los días"


def test_en_el_telefono_la_categoria_elegida_tambien_lleva_borde(libros):
    at = abrir_app("2222")
    borde = lambda: re.findall(r'> \.st-key-([\w-]+)\{box-shadow', _md(at))   # noqa: E731
    assert borde() == []
    sel = next(s for s in at.selectbox if s.label == "Categoría")
    sel.set_value(next(o for o in sel.options if o.split(",")[0] not in ("Todos",)).split(",")[0]).run()
    sin_errores(at)
    assert [b for b in borde() if b.startswith("tbfijo_movil")] == borde() != []
    assert 'class="tb-mas"' in _md(at), "la categoría se ve siempre: no marca el botón «Filtros»"


# ------------------------------------------------ v6.5: columna Cliente; BL y Modelo solos
def _renombrar_cliente(libro):
    """Como queda el Sheet real: «Cliente» en vez de «CLIENTE / STOCK» o «CLIENTE_STOCK»."""
    for h in libro.hojas:
        for (f, c), v in list(h.celdas.items()):
            if f == 1 and str(v).replace("_", "").replace(" ", "").replace("/", "").upper() == "CLIENTESTOCK":
                h.celdas[(f, c)] = "Cliente"


@pytest.mark.parametrize("encabezado", ["Cliente", "CLIENTE / STOCK", "CLIENTE_STOCK"])
def test_cliente_se_lee_con_el_encabezado_nuevo_y_con_los_anteriores(encabezado):
    df = sio._df_desde_valores([["BL", encabezado], ["X", "BIONUCLEAR"]], sio.ALL_COLUMNS)
    assert df.loc[0, sio.COL_CLIENTE_STOCK] == "BIONUCLEAR"
    assert [c for c in df.columns if "cliente" in c.lower()] == [sio.COL_CLIENTE_STOCK], "no queda como columna suelta"


def test_cliente_en_carga_suelta_se_guarda_bajo_cliente(libros):
    """La pestaña no tiene la columna: la app la crea y la llama «Cliente»."""
    at = ir(abrir_app("1111"), "Agregar")
    at.selectbox(key="alta_categoria").set_value("Carga Suelta").run()
    for rotulo, valor in (("BL *", "CS-CLI"), ("Descripción del producto *", "Baterías"), ("Cliente", "RAEM")):
        next(t for t in at.text_input if t.label == rotulo).set_value(valor)
    boton(at, "Guardar embarque").click().run()
    sin_errores(at)
    h = libros.LIBRO.hoja("Carga Suelta")
    assert h.valor(fila_de(h, "CS-CLI"), "Cliente") == "RAEM"


def test_archivar_con_el_sheet_renombrado_no_duplica_la_columna(libros):
    _renombrar_cliente(libros.LIBRO)
    ok, mensaje = sio.marcar_como_recibido("MON-DECL", "Montacargas", fecha_almacen=sio.hoy_rd())
    assert ok, mensaje
    rec = libros.LIBRO.hoja("Recibido (Mes)")
    encabezados = [str(v) for (f, _), v in rec.celdas.items() if f == 1]
    assert [e for e in encabezados if "cliente" in e.lower()] == ["Cliente"]
    assert rec.valor(fila_de(rec, "MON-DECL"), "Cliente") == "Cliente Y"


def test_transito_bl_y_modelo_solos_y_el_resto_al_abrir(libros):
    _renombrar_cliente(libros.LIBRO)
    html = _md(abrir_app("2222"))
    assert "BL y OC" not in html and "Modelo y cliente" not in html and "Cant.<" not in html and ">Cantidad<" in html
    fila = lambda bl: next(p for p in html.split('<details class="tb-f"') if f">{bl}</b>" in p)   # noqa: E731
    renglon, abierta = fila("GRL-2").split("</summary>", 1)
    assert "4500002" not in renglon and "<small>OC</small>4500002" in abierta
    renglon, abierta = fila("MON-TRANSITO").split("</summary>", 1)
    datos = abierta.split("Ver ficha completa")[0]
    assert "GLP050" in renglon and "STOCK" not in renglon
    assert '<span class="tb-solo-m"><small>Modelo</small>GLP050' in datos, "en PC ya está en la tabla"
    assert "<small>Cliente</small>STOCK" in datos and "Fecha de salida" in datos and "<small>BL</small>" not in datos
    assert "Categoría" not in datos and "Vía" not in datos and "<small>OC</small>" not in datos


def test_lo_que_llega_pronto_dice_en_cuantos_dias_una_sola_vez(libros):
    at = abrir_app("2222")
    html = _md(at)
    assert not [b for b in at.button if "Próximos" in str(b.label)]
    for bl, texto in (("MON-PROXIMO", "Llega en 2 días"), ("AIR-2", "Llega mañana")):
        renglon = next(p for p in html.split('<details class="tb-f"') if f">{bl}</b>" in p).split("</summary>")[0]
        assert renglon.count(texto) == 2, "una vez en la tabla y otra en la versión de teléfono"
        assert ">en 2 días<" not in renglon and ">mañana<" not in renglon
    assert "Llega pronto" not in html


# ------------------------------------------------ v6.6: los filtros mandan sobre toda la pantalla
def _filtro(at, rotulo):
    return next(s for s in at.selectbox if s.label == rotulo)


def _elegir(at, rotulo, texto):
    """Elige por el texto que se ve en la lista."""
    s = _filtro(at, rotulo)
    s.set_value(next(o for o in s.options if o == texto)).run()
    sin_errores(at)


def _cuenta(at, titulo):
    return int(next(str(b.label) for b in at.button if str(b.label).startswith(titulo + "\n")).split("\n\n")[1])


def _barra(at):
    pares = [str(o).rsplit(" · ", 1) for o in at.segmented_control(key="categoria_activa").options]
    return {c: int(n) for c, n in ((p[0], p[1]) for p in pares if len(p) == 2)}


def _filas_vistas(at):
    return _md(at).count('"tb-g tb-gT"')


def _todo_cuadra(at):
    """Contenedor, barra de categorías, Marítimo + Aéreo y tabla dicen el mismo número."""
    html, barra = _md(at), _barra(at)
    total = _cuenta(at, "En tránsito")
    por_via = sum(int(n) for n in re.findall(r'(?:Marítimo|Aéreo): <b class="tb-n">(\d+)</b>', html))
    por_cat = sum(n for c, n in barra.items() if c != "Todos" and not c.startswith("Puerto"))
    assert total == _filas_vistas(at) == por_via == por_cat == barra["Todos"], (total, _filas_vistas(at), por_via, barra)
    return total


def test_filtros_en_el_orden_pedido(libros):
    at = abrir_app("2222")
    assert [s.label for s in at.selectbox if s.label != "Categoría"] == ["Empresa", "Llegada por mes", "País de origen"]


def test_todo_cambia_con_cada_filtro(libros, monkeypatch):
    import ui_componentes as ui
    monkeypatch.setattr(ui, "TOPE_LISTA", 500)
    at = abrir_app("2222")
    todos = _todo_cuadra(at)
    for rotulo in ("Empresa", "Llegada por mes", "País de origen"):
        suma = 0
        for opcion in [o for o in _filtro(at, rotulo).options][1:]:
            _elegir(at, rotulo, opcion)
            n = _todo_cuadra(at)
            assert 0 < n, f"{rotulo} = {opcion} se ofrece y no tiene nada"
            suma += n
        assert suma == todos, "entre todas las opciones suman el total"
        _elegir(at, rotulo, _filtro(at, rotulo).options[0])
    at.text_input(key="busca_Todos").set_value("yale").run()
    assert 0 < _todo_cuadra(at) < todos


def test_cada_filtro_ofrece_solo_lo_que_hay_y_nunca_queda_en_blanco_por_otro(libros):
    at = abrir_app("2222")
    _elegir(at, "País de origen", "Japón")                       # solo Antillana
    _elegir(at, "Empresa", "Motor Ibérico")
    assert _filtro(at, "País de origen").value == "Todos" and _cuenta(at, "En tránsito") > 0
    assert "Japón" not in _filtro(at, "País de origen").options


def test_el_filtro_sigue_puesto_al_cambiar_de_categoria(libros):
    at = abrir_app("2222")
    _elegir(at, "Empresa", "Antillana Comercial")
    esperado = _barra(at)["Montacargas"]
    at.segmented_control(key="categoria_activa").set_value("Montacargas").run()
    assert _filtro(at, "Empresa").value == "Antillana Comercial" and _cuenta(at, "En tránsito") == esperado
    at.segmented_control(key="categoria_activa").set_value("Generadores").run()       # Tecnicaribe
    assert _barra(at)["Generadores"] == 0 == _cuenta(at, "En tránsito")
    at.segmented_control(key="categoria_activa").set_value("Puerto/Aeropuerto · Estatus").run()
    next(b for b in at.button if str(b.key) == "limpiar_puerto").click().run()
    assert _filtro(at, "Empresa").value == "Antillana Comercial"


def test_recibidas_y_avisos_siguen_los_filtros(libros):
    _recibir_este_mes(libros, 3)
    at = abrir_app("1111")
    assert any("ETA que la app no puede" in w.value for w in at.warning)
    total = _cuenta(at, "Recibidas")
    _elegir(at, "Empresa", "Tecnicaribe")
    n = _cuenta(at, "Recibidas")
    assert n < total and not any("ETA que la app no puede" in w.value for w in at.warning), "el ETA ilegible es de Motor Ibérico"
    _tocar(at, "tbk", "_Recibidas")
    assert _md(at).count('"tb-g tb-gH"') == n == _cuenta(at, "Recibidas")


def test_la_semana_tocada_tambien_filtra_los_contenedores_y_se_suelta_si_queda_vacia(libros):
    at = abrir_app("2222")
    toque = lambda: next(s for s in at.segmented_control if s.key == "tbtoque_sem_todos")   # noqa: E731
    total = _cuenta(at, "En tránsito")
    toque().set_value(0).run()
    sin_errores(at)
    n = _cuenta(at, "En tránsito")
    assert 0 < n < total and _filas_vistas(at) == n
    _elegir(at, "Empresa", "Tecnicaribe")                       # nada en esta semana
    assert _cuenta(at, "En tránsito") == _filas_vistas(at) > 0


# ------------------------------------------------ v6.8: Aduanas y Adicionales (DECISIONS #78)
def _desglose_en(html):
    """{'Aduanas': [...], 'Adicionales': [...]} tal como se leen en pantalla."""
    renglones = re.findall(r"<span>(Aduanas|Adicionales): (.*?)</span>", html)
    return {nombre: re.findall(r"<b>(.*?)</b>", resto) for nombre, resto in renglones}


def _html_con(at, texto):
    return next(m.value for m in at.markdown if texto in m.value and "pago-desglose" in m.value)


def test_pagos_dice_cuanto_es_de_aduanas_y_cuanto_de_adicionales(libros):
    at = abrir_app("2222", "Estatus de Pago")
    # Libro de prueba: ADUANAS 1,200,000.50 (la de 800,000 y la de 100 ya están cotejadas; «abc» no es un monto);
    # adicionales RD$ 25,000 - 500 y US$ 350 + 2,100. HIS-1 y HIS-2 están pagados y no cuentan.
    assert _desglose_en(_html_con(at, "Pendientes por antigüedad")) == {
        "Aduanas": ["RD$ 1,200,000.50"], "Adicionales": ["RD$ 24,500.00", "US$ 2,450.00"]}
    sin_errores(at)
    at.session_state["pago_filtro_empresa"] = "Tecnicaribe"
    at.run()   # sigue el filtro: ELE-1 tiene su única aduana cotejada
    assert _desglose_en(_html_con(at, "Pendientes por antigüedad")) == {"Aduanas": ["RD$ 0.00"], "Adicionales": ["RD$ 0.00"]}


def test_pagados_no_lleva_el_desglose_de_lo_pendiente(libros):
    at = abrir_app("2222", "Estatus de Pago")
    at.session_state["pago_filtro_estado"] = "cerrados"
    at.run()
    assert not any("Aduanas: " in m.value for m in at.markdown)
    sin_errores(at)


def test_plan_para_captura_suma_solo_los_expedientes_de_la_lista(libros):
    at = abrir_app("1111", "Estatus de Pago")
    at.session_state["plan_abierto"] = True
    at.session_state["plan_captura"] = ["MON-PUERTO", "MON-DECL"]
    at.run()
    html = _html_con(at, "Plan de pagos")
    assert _desglose_en(html) == {"Aduanas": ["RD$ 1,200,000.50"], "Adicionales": ["US$ 2,450.00"]}
    at.session_state["plan_captura"] = ["MON-DECL"]
    at.run()
    assert _desglose_en(_html_con(at, "Plan de pagos")) == {"Aduanas": ["RD$ 0.00"], "Adicionales": ["US$ 2,100.00"]}
    sin_errores(at)


def test_aduanas_mas_adicionales_es_el_total_por_pagar():
    """Con cualquier mezcla de conceptos, cotejos y pagados, el desglose cuadra con «Total por pagar»."""
    import random
    import pandas as pd
    import logica
    import pagos
    rnd = random.Random(68)
    for _ in range(60):
        filas = []
        for i in range(rnd.randint(1, 12)):
            f = {c: "" for c in sio.COLUMNAS_PAGOS}
            f["BL"] = f"X-{i}"
            con = rnd.sample(sio.CONCEPTOS_PAGO, rnd.randint(1, 6))
            f.update({c: f"{rnd.randint(1, 9_999_999) / 100:,.2f}" for c in con})
            f["Conceptos_Pagados"] = ", ".join(rnd.sample(con, rnd.randint(0, len(con))))
            f["Estado_Pago"] = rnd.choice(["", "Pendiente", "Pagado"])
            filas.append(f)
        vacio = pd.DataFrame(columns=["BL"])
        enr = logica.enriquecer_pagos(pd.DataFrame(filas), vacio, vacio)
        total = logica.resumen_pagos(enr)["total_por_pagar"]
        aduanas, dop, usd = pagos._desglose_pendiente(enr.to_dict("records"))
        assert aduanas + dop == pytest.approx(total["DOP"]) and usd == pytest.approx(total["USD"])


# ------------------------------------------------ revisión del 23 dic 2026 (v7.0): cada una falla en la v6.9
def _google_caido(libros):
    libros.LIBRO.values_batch_get = lambda *a, **k: (_ for _ in ()).throw(__import__("fake_gspread").api_error(503))


def test_corregir_un_pago_conserva_su_fecha(libros):
    """«Corregir fecha y/o extra» abría con la fecha de HOY: cambiar solo el extra le movía la fecha al pago."""
    at = abrir_app("1111", "Estatus de Pago")
    at.selectbox(key="sel_bl_pago_real").set_value("HIS-1").run()
    at.checkbox(key="corregir_pago_real_HIS-1").check().run()
    campo = next(d for d in at.date_input if str(d.key).startswith("fecha_pago_real_HIS-1"))
    assert campo.value == HOY() - timedelta(days=28)
    next(n for n in at.number_input if str(n.key).startswith("extra_dop_pago_real_HIS-1")).set_value(9000.0)
    at.button(key="btn_pago_real").click()
    at.run()
    p = libros.LIBRO.hoja("Pagos")
    f = fila_de(p, "HIS-1")
    assert p.valor(f, "PagoRealizado_DOP") == 9000.0
    assert p.valor(f, "Fecha_PagoRealizado") == (HOY() - timedelta(days=28)).isoformat()


def test_corregir_la_fecha_saludable_parte_de_la_que_hay(libros):
    at = abrir_app("1111", "Estatus de Pago")
    at.selectbox(key="sel_bl_sin_mora").set_value("MON-PUERTO").run()
    at.checkbox(key="corregir_sin_mora_MON-PUERTO").check().run()
    assert next(d for d in at.date_input if str(d.key).startswith("fecha_sin_mora_MON-PUERTO")).value == HOY() + timedelta(days=3)


def test_si_google_falla_se_sigue_viendo_la_ultima_lectura(libros):
    """Con Google caído, todas las secciones salían vacías, como si no hubiera datos."""
    import streamlit as st
    at = abrir_app("2222", "Histórico")
    assert any("HIS-2" in m.value or "HIS-5" in m.value or "HIS-1" in m.value for m in at.markdown)
    _google_caido(libros)
    st.cache_data.clear()                     # = venció la caché de lectura
    for seccion, bl in (("Histórico", "HIS-"), ("Dashboard", "MON-TRANSITO"), ("Estatus de Pago", "MON-PUERTO")):
        ir(at, seccion)
        assert any(bl in m.value for m in at.markdown), seccion
        assert any("No se pudieron leer" in e.value for e in at.error), f"{seccion}: el fallo se avisa"
        sin_errores(at)


def test_sin_ninguna_lectura_no_se_dice_que_no_hay_datos(libros):
    _google_caido(libros)
    at = abrir_app("2222")
    for seccion in VIEWER:
        ir(at, seccion)
        assert any("No se pudieron leer" in e.value for e in at.error), seccion
        dichos = " ".join(i.value for i in at.info)
        assert "Todavía no hay" not in dichos and "No hay expedientes" not in dichos, f"{seccion}: {dichos}"


def test_la_ficha_y_el_excel_no_traen_columnas_internas(libros):
    import ui_componentes as ui
    at = abrir_app("2222")
    assert not any("MesETA" in m.value for m in at.markdown)
    tabla = ui.tabla_exportable(ui.enriquecer(sio.cargar_todo()["activos"]))
    assert "MesETA" not in tabla.columns
    fila = tabla[tabla["BL"] == "GEN-1"].iloc[0]
    assert fila["Empresa"] == "Tecnicaribe", "la tabla en pantalla empieza por la empresa; el Excel no la traía"


def test_herramientas_sirve_aunque_no_haya_embarques_activos(libros):
    """El respaldo, la bitácora y «Releer estructura» desaparecían justo cuando más falta hacen."""
    for cat in sio.CATEGORIAS:
        h = libros.LIBRO.hoja(cat)
        h.celdas = {k: v for k, v in h.celdas.items() if k[0] == 1}
    at = abrir_app("1111", "Herramientas")
    for texto in ("Generar respaldo", "Ver bitácora", "Releer estructura"):
        assert boton(at, texto)
    sin_errores(at)


def test_el_pais_se_escribe_igual_en_transito_y_en_lo_recibido(libros):
    """El Histórico decía «USA» y Tránsito «Estados Unidos»: en «Recibidas» el filtro País no encontraba nada."""
    r = libros.LIBRO.hoja("Recibido (Mes)")
    for fila, pais in ((2, "USA"), (3, "usa"), (6, "")):
        r.celdas.pop((fila, 4), None)
        if pais:
            r.celdas[(fila, 4)] = pais
    f = fila_de(r, "HIS-2")
    r.celdas[(f, r.columna("Fecha_Recibido"))] = HOY().isoformat()
    r.celdas[(f, r.columna("Fecha_Almacen"))] = HOY().isoformat()
    at = abrir_app("2222")
    paises = next(s for s in at.selectbox if s.label == "País de origen").options
    assert "Estados Unidos" in paises and "usa" not in paises and "USA" not in paises
    ir(at, "Histórico")
    paises = next(s for s in at.selectbox if s.label == "País").options
    assert "Estados Unidos" in paises and not {"usa", "USA", "Sin especificar"} & set(paises)
    sin_errores(at)


def test_un_bl_con_otras_mayusculas_es_el_mismo_embarque(libros):
    """Pagos trata «grl-1» y «GRL-1» como el mismo expediente; el alta en otra categoría lo dejaba entrar."""
    at = abrir_app("1111", "Agregar")
    antes = escrituras_fuera_de_log(libros.LIBRO)
    at.text_input[0].set_value("grl-1")
    at.text_input[1].set_value("Repetido")
    boton(at, "Guardar embarque").click()
    at.run()
    assert any("Ya existe un embarque" in e.value for e in at.error)
    assert escrituras_fuera_de_log(libros.LIBRO) == antes
    ir(at, "Editar")                          # corregir solo las mayúsculas del propio BL sí se puede
    at.selectbox(key="sel_editar").set_value(next(o for o in at.selectbox(key="sel_editar").options if o.startswith("GEN-1"))).run()
    next(t for t in at.text_input if t.label == "BL").set_value("Gen-1")
    boton(at, "Guardar cambios").click()
    at.run()
    assert not at.error, [e.value for e in at.error]
    assert fila_de(libros.LIBRO.hoja("Generadores"), "Gen-1")


def test_el_alta_se_ve_en_pagos_aunque_la_lectura_de_fondo_pase_en_medio(libros, monkeypatch):
    """El calentador puede releer entre guardar el embarque y crear su fila en Pagos: Pagos quedaba viejo 45 s."""
    import vistas_admin
    original = vistas_admin.sincronizar_pagos_con_transito

    def con_lectura_en_medio(*a, **k):
        sio._cargar_todo_remoto()
        return original(*a, **k)
    monkeypatch.setattr(vistas_admin, "sincronizar_pagos_con_transito", con_lectura_en_medio)
    at = abrir_app("1111", "Agregar")
    at.text_input[0].set_value("NUEVO-7")
    at.text_input[1].set_value("Equipo")
    boton(at, "Guardar embarque").click()
    at.run()
    sin_errores(at)
    assert "NUEVO-7" in set(sio.cargar_todo()["pagos"]["BL"])


def test_compras_no_ve_los_pagos_aunque_falte_el_sheet_de_ordenes(libros, monkeypatch):
    import conftest
    monkeypatch.setitem(conftest.SECRETS["pins"], "444444", {"nombre": "David Tejeda", "rol": "compras"})
    at = abrir_app("444444")
    assert at.session_state["rol"] == "compras"
    assert not [s for s in at.segmented_control if s.key == "seccion_actual" and "Estatus de Pago" in s.options]
    ir(at, "Estatus de Pago")
    assert at.session_state["seccion_actual"] == "Dashboard"


def test_la_fecha_saludable_se_lee_como_las_demas(libros):
    at = abrir_app("2222", "Estatus de Pago")
    html = next(m.value for m in at.markdown if "Fecha saludable" in m.value and "MON-PUERTO" in m.value)
    limite = HOY() + timedelta(days=3)
    assert f"Fecha saludable</small>{sio.formato_eta(limite)}" in html and limite.isoformat() not in html


@pytest.mark.parametrize("vista", ["pagos", "puerto", "historico", "liquidacion", "analitica"])
def test_filtrar_con_la_pantalla_abierta_usa_la_lectura_vigente(libros, vista):
    """Un filtro recalcula solo su vista con los datos de cuando se abrió la pantalla: quien la dejaba abierta y
    solo filtraba podía ver los de horas atrás. Aquí la vista recibe una lectura vieja y debe dibujar la de ahora."""
    from streamlit.testing.v1 import AppTest

    def guion():
        import streamlit as st
        import estado_prueba
        import sheets_io as sio
        sio.get_spreadsheet = lambda: estado_prueba.LIBRO
        sio.get_spreadsheet_taller = lambda: estado_prueba.TALLER
        vista, viejo = st.session_state["vista"], st.session_state["viejo"]
        st.session_state["rol"] = "viewer"
        import analitica, logica, pagos, ui_componentes as ui, vistas_admin as va   # noqa: E401
        if vista == "pagos":
            pagos._panel_embarques(viejo, False)
        elif vista == "analitica":
            analitica.panel_analitica(viejo)
        elif vista == "puerto":
            ui._vista_puerto(logica._en_proceso(logica.enriquecer(viejo["activos"])), "viewer", viejo)
        else:
            df = va._preparar_historico(viejo["historico"])
            if vista == "historico":
                va._historico_vista(df, "viewer", "", "", viejo)
            else:
                va._liquidacion_vista(df, "viewer", viejo)

    at = AppTest.from_function(guion, default_timeout=60)
    from conftest import SECRETS
    for k, v in SECRETS.items():
        at.secrets[k] = v
    sio.get_spreadsheet = lambda: libros.LIBRO
    viejo = sio.cargar_todo()
    libro = libros.LIBRO
    libro.hoja("Pagos").append_rows([[{"BL": "RECIEN", "Descripcion": "Nuevo", "ADUANAS": "5"}.get(c, "") for c in sio.COLUMNAS_PAGOS]])
    m = libro.hoja("Montacargas")
    m.append_rows([["RECIEN", "Nuevo", "1", "Vietnam", (HOY() - timedelta(days=2)).isoformat(), "SI"]])
    r = {"BL": "RECIEN", "Descripcion": "Nuevo", "Pais_Origen": "Vietnam", "Fecha_Recibido": HOY().isoformat(),
         "Fecha_Almacen": HOY().isoformat(), "Fecha_Llegada_Puerto": HOY().isoformat(), "Categoria_Origen": "Montacargas"}
    libro.hoja("Recibido (Mes)").append_rows([[r.get(c, "") for c in sio.COLUMNAS_RECIBIDO]])
    sio.invalidar_caches()
    at.session_state["vista"], at.session_state["viejo"] = vista, viejo
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    buscado = "Vietnam" if vista == "analitica" else "RECIEN"
    visto = [m.value for m in at.markdown]
    if vista == "analitica":   # un país con un solo embarque no sale en la gráfica: se busca en su filtro
        visto = [str(o) for o in at.selectbox(key="an_f_pais").options]
    assert any(buscado in v for v in visto), f"{vista}: sigue con la lectura vieja"


def test_la_paginacion_es_la_misma_en_todas_las_tablas(libros, monkeypatch):
    """Tránsito decía «Ver los N restantes», el Histórico «Mostrar más (N restantes)» y Pagos «Mostrar 20 más»."""
    import ui_componentes as ui
    monkeypatch.setattr(ui, "TOPE_LISTA", 3)
    at = abrir_app("2222")
    total = int(next(str(b.label).split("(")[1][:-1] for b in at.button if str(b.label).startswith("Mostrar todos (")))
    assert total > 3 and any(f"Mostrando 3 de {total}" in c.value for c in at.caption)
    boton(at, "Mostrar 3 más").click()
    at.run()
    assert any(f"Mostrando 6 de {total}" in c.value for c in at.caption)
    boton(at, "Mostrar todos").click()
    at.run()
    assert not [c for c in at.caption if "Mostrando" in c.value]
    boton(at, "Mostrar menos").click()
    at.run()
    assert any(f"Mostrando 3 de {total}" in c.value for c in at.caption)
    boton(at, "Mostrar todos").click()
    at.run()
    at.text_input(key="busca_Todos").set_value("a").run()          # otro filtro: otra vez la primera página
    assert not [b for b in at.button if b.label == "Mostrar menos"]
    sin_errores(at)


def test_tocar_un_contenedor_es_una_sola_pasada(libros, monkeypatch):
    """Cada toque dibujaba la pantalla dos veces: una para enterarse y otra para aplicar el filtro."""
    import pagos
    at = abrir_app("2222", "Estatus de Pago")
    veces, original = [], pagos.mostrar_dashboard_pagos
    monkeypatch.setattr(pagos, "mostrar_dashboard_pagos", lambda *a, **k: (veces.append(1), original(*a, **k)))
    next(b for b in at.button if str(b.key).startswith("tbkpagos_verde")).click()
    at.run()
    assert len(veces) == 1 and at.session_state["pago_filtro_estado"] == "cerrados"
    next(b for b in at.button if str(b.key).startswith("tbkpagos_verde")).click()
    at.run()
    assert at.session_state["pago_filtro_estado"] == "abiertos", "tocar el activo lo quita"


@pytest.mark.parametrize("libro,seccion,buscado", [("TALLER", "Repuesto y Taller", "Cummins Inc"),
                                                   ("ORDENES", "Órdenes de compra", "4300000455")])
def test_taller_y_ordenes_tambien_conservan_su_ultima_lectura(libros, libro, seccion, buscado):
    import streamlit as st
    from fake_gspread import api_error
    at = abrir_app("1111", "Estatus de Pago" if libro == "TALLER" else seccion, ordenes=libro == "ORDENES")
    assert any(buscado in m.value for m in at.markdown)

    def caido(*a, **k):
        raise api_error(503)
    getattr(libros, libro).values_get = getattr(libros, libro).values_batch_get = caido
    st.cache_data.clear()
    at.run()
    sin_errores(at)
    assert any(buscado in m.value for m in at.markdown), "sigue viéndose lo último que se leyó"
    assert any("Lo que ves es de las" in e.value for e in at.error)


def test_con_google_caido_no_se_espera_en_cada_clic(libros):
    """Cada clic volvía a hacer los cinco intentos (~30 s de espera). Solo espera el primero; ↻ Actualizar reintenta."""
    import streamlit as st
    at = abrir_app("2222", "Histórico")
    intentos, original = [], libros.LIBRO.values_batch_get
    fallar = __import__("fake_gspread").api_error(503)

    def caido(*a, **k):
        intentos.append(1)
        raise fallar
    libros.LIBRO.values_batch_get = caido
    st.cache_data.clear()
    at.run()
    n = len(intentos)
    assert n and any("Lo que ves es de las" in e.value for e in at.error)
    for seccion in ("Dashboard", "Estatus de Pago", "Histórico"):
        ir(at, seccion)
        assert any("Lo que ves es de las" in e.value for e in at.error)
    assert len(intentos) == n, "los clics siguientes no vuelven a esperar a Google"
    at.button(key="refrescar_top").click()
    at.run()
    assert len(intentos) > n, "↻ Actualizar sí lo vuelve a intentar"
    libros.LIBRO.values_batch_get = original
    sio._cargar_todo_remoto()                  # lo que hace el calentador cuando Google vuelve
    at.run()
    assert not at.error, "al volver Google, el aviso se quita solo"


def test_buscar_en_transito_sin_nada_recibido_este_mes(libros):
    """Del día 1 de cada mes hasta la primera recepción, escribir en «Buscar» tumbaba la pantalla de Tránsito."""
    r = libros.LIBRO.hoja("Recibido (Mes)")
    r.celdas = {k: v for k, v in r.celdas.items() if k[0] == 1}
    at = abrir_app("2222")
    at.text_input(key="busca_Todos").set_value("yale").run()
    sin_errores(at)
    assert any("Yale" in m.value for m in at.markdown)


# ------------------------------------------------------------------ v7.3
def _editar(at, bl, fila):
    at.session_state["editar_bl"], at.session_state["editar_fila"] = bl, fila
    return ir(at, "Editar")


@pytest.mark.parametrize("bl,hoja,escrita,queda", [
    ("GRL-2", "General", "AEREO", "Aéreo"), ("AIR-1", "Aéreos", "", "Aéreo"), ("GRL-1", "General", "MARITIMO", "Marítimo")])
def test_editar_no_cambia_la_via_escrita_a_mano(libros, bl, hoja, escrita, queda):
    """«AEREO» (así está en el Sheet real), o la vía vacía en Aéreos, salía como Marítimo y guardar otro campo lo escribía."""
    h = libros.LIBRO.hoja(hoja)
    f = fila_de(h, bl)
    h._poner(f, h.columna("Via_Transporte"), escrita)
    at = _editar(abrir_app("1111"), bl, f)
    next(t for t in at.text_input if t.label == "Descripción").set_value("Otra descripción")
    boton(at, "Guardar cambios").click().run()
    sin_errores(at)
    assert h.valor(f, "Descripcion") == "Otra descripción" and h.valor(f, "Via_Transporte") == queda


def _corregir_bl(libros, viejo, nuevo, hoja="Montacargas"):
    at = _editar(abrir_app("1111"), viejo, fila_de(libros.LIBRO.hoja(hoja), viejo))
    next(t for t in at.text_input if t.label == "BL").set_value(nuevo)
    boton(at, "Guardar cambios").click().run()
    sin_errores(at)
    ir(at, "Estatus de Pago")
    return at


def test_corregir_un_bl_se_lleva_su_expediente_de_pagos(libros):
    """Los montos se quedaban con el BL viejo y aparecía otra fila, vacía, con el nuevo."""
    p = libros.LIBRO.hoja("Pagos")
    f = fila_de(p, "MON-PUERTO")
    antes = dict(p.celdas)
    _corregir_bl(libros, "MON-PUERTO", "MON-PUERTO-OK")
    assert not filas_con(p, "MON-PUERTO") and filas_con(p, "MON-PUERTO-OK") == [f]
    distintas = {c for (r, c) in antes if r == f and p.real(r, c) != antes[(r, c)]}
    assert distintas <= {p.columna(n) for n in ("BL", "Fecha_Actualizacion", "Actualizado_Por", "Llegada", "Empresa")}


def test_corregir_un_bl_no_pisa_otro_expediente(libros):
    p = libros.LIBRO.hoja("Pagos")
    p.append_rows([["", "MON-NUEVO"]])
    f = fila_de(p, "MON-PUERTO")
    _corregir_bl(libros, "MON-PUERTO", "MON-NUEVO")
    assert filas_con(p, "MON-PUERTO") == [f] and len(filas_con(p, "MON-NUEVO")) == 1


def test_corregir_un_parcial_no_mueve_el_expediente_que_comparten(libros):
    h, p = libros.LIBRO.hoja("Montacargas"), libros.LIBRO.hoja("Pagos")
    p.append_rows([["", "MON-DUP"]])
    f = fila_de(p, "MON-DUP")
    at = _editar(abrir_app("1111"), "MON-DUP", fila_de(h, "MON-DUP"))
    next(t for t in at.text_input if t.label == "BL").set_value("MON-DUP-2")
    boton(at, "Guardar cambios").click().run()
    assert filas_con(p, "MON-DUP") == [f]


def test_eta_vacio_no_manda_a_normalizar(libros):
    """El aviso mandaba a Normalizar fechas, que con un ETA vacío salía en blanco."""
    h = libros.LIBRO.hoja("Agrícola")
    h._poner(2, h.columna("Llegada a Puerto (ETA)"), "")
    at = abrir_app("1111")
    assert any("no tienen ETA" in w.value for w in at.warning) and not any("Normalizar" in w.value for w in at.warning)
    ir(at, "Herramientas")
    sin_errores(at)
    assert any("no tienen ETA" in i.value and "AGR-1" in i.value for i in at.info)
    assert any("sin ETA" in e.label for e in at.expander) and not any("ilegible" in e.label for e in at.expander)


def test_salida_futura_no_muestra_dias_negativos(libros):
    h = libros.LIBRO.hoja("Montacargas")
    h._poner(fila_de(h, "MON-TRANSITO"), h.columna("Fecha_Salida"), (HOY() + timedelta(days=3)).isoformat())
    at = abrir_app("1111")
    assert not any("-3 días" in m.value for m in at.markdown)


def test_pagos_avisa_de_celdas_que_lee_mal_y_de_lo_que_quedo_suelto(libros):
    p = libros.LIBRO.hoja("Pagos")
    f = fila_de(p, "MON-PUERTO")
    p._poner(f, p.columna("HIT"), "aws")
    p._poner(f, p.columna("TRANSPORTE"), "55,00")
    g = fila_de(p, "HIS-2")
    p._poner(g, p.columna("Fecha_PagoRealizado"), "2026-11-2025")
    p.append_rows([["", "HIS-5"], ["", "his-5"], ["", "BL-VIEJO"]])
    at = ir(abrir_app("1111"), "Estatus de Pago")
    sin_errores(at)
    dicho = "\n".join(m.value for m in at.markdown)
    for texto in ("«aws» en HIT no es un número", "«55,00» en TRANSPORTE se está leyendo como 55.00",
                  "«2026-11-2025» en Fecha_PagoRealizado se está leyendo como 20 nov 2026", "HIS-5: está en las filas",
                  "SIN-TRANSITO: tiene montos pendientes", "1 fila(s) sin montos cuyo BL ya no está"):
        assert texto in dicho, texto
    otro = ir(abrir_app("2222"), "Estatus de Pago")
    assert not any("«aws»" in m.value for m in otro.markdown), "solo el administrador"


# ------------------------------------------------------------------ Predictor (v7.4)
def _con_predictor(monkeypatch, filas=None):
    """Sheet falso del Predictor y su secret."""
    import conftest
    import predictor
    from fake_gspread import FakeSpreadsheet
    libro = FakeSpreadsheet({"Predictor": [[f] for f in (filas or predictor.a_filas("<p>herramienta</p>"))]})
    monkeypatch.setattr(predictor, "get_spreadsheet_predictor", lambda: libro)
    monkeypatch.setitem(conftest.SECRETS, "PREDICTOR_SHEET_ID", "falso-predictor")
    return libro


def test_predictor_lo_ven_administrador_y_visualizacion(libros, monkeypatch):
    _con_predictor(monkeypatch)
    for pin, lo_ve in (("1111", True), ("2222", True), ("333333", False)):
        at = abrir_app(pin, "Predictor")
        sin_errores(at)
        assert ("Predictor" in at.segmented_control(key="seccion_actual").options) == lo_ve
        assert (at.session_state["seccion_actual"] == "Predictor") == lo_ve
        assert bool(at.get("iframe")) == lo_ve


def test_predictor_con_la_hoja_incompleta_avisa_y_se_recupera(libros, monkeypatch):
    import predictor
    filas = predictor.a_filas("<p>herramienta</p>")
    _con_predictor(monkeypatch, filas[:-1] + [filas[-1][:-4]])
    at = abrir_app("1111", "Predictor")
    assert not at.exception
    assert any("incompleto" in e.value for e in at.error)
    _con_predictor(monkeypatch)          # al volver a subirla abre sin reiniciar la app: el fallo no queda guardado
    at.run()
    sin_errores(at)
    assert at.get("iframe")


def test_predictor_ida_y_vuelta_en_varias_partes():
    import random
    import predictor
    html = "".join(random.Random(1).choices("abcdefghijklmnñáé0123456789 <>", k=120_000))
    filas = predictor.a_filas(html)
    assert len(filas) > 3 and max(map(len, filas)) <= 32_767
    assert predictor.de_filas(filas + ["", ""]) == html
    for mala in ([], ["otra cosa"], filas[:-1], [filas[0], *reversed(filas[1:])]):
        with pytest.raises(ValueError):
            predictor.de_filas(mala)


# ------------------------------------------------------------------ v7.5: Pagos cerrados
def _preparar_cierre(libros):
    """Pagos con los casos que deciden si un expediente se cierra. Devuelve la pestaña."""
    p = libros.LIBRO.hoja("Pagos")
    cols = list(sio.COLUMNAS_PAGOS)

    def agrega(bl, **kw):
        base = {"BL": bl, "Fecha_Actualizacion": "2026-11-01 08:00:00", **kw}
        p.append_rows([[base.get(c, "") for c in cols]])
    agrega("HIS-5")                                                        # recibido hace 60 días, sin cargos
    agrega("HIS-3", PagoRealizado_DOP="40000")                             # sin conceptos, pero con dinero anotado
    agrega("HIS-4", ADUANAS=1000, Fecha_PagoRealizado=(HOY() - timedelta(days=3)).isoformat())   # pagado hace 3 días
    agrega("GRL-2", ADUANAS=1000, Fecha_PagoRealizado=(HOY() - timedelta(days=30)).isoformat())  # pagado, sigue activo
    return p


def _hoja_o_nada(libro, titulo):
    return next((h for h in libro.hojas if h.title == titulo), None)


def _bls(hoja):
    return [str(hoja.real(r, hoja.columna("BL"))) for r in range(2, 200) if hoja.real(r, hoja.columna("BL")) != ""]


def _cerrar(at):
    ir(at, "Estatus de Pago")
    at.toggle(key="cierre_abierto").set_value(True).run()
    at.button(key="btn_cerrar_pagos").click().run()
    sin_errores(at)
    return at


def test_cerrar_mueve_solo_lo_que_ya_no_se_trabaja_y_no_pierde_nada(libros):
    import logica
    assert logica.CERRADO == sio.COL_CERRADO
    p = _preparar_cierre(libros)
    f = fila_de(p, "HIS-1")
    p._poner(f, p.columna("ADUANAS"), 500000)
    p.formato(f, p.columna("ADUANAS"), "500,000.00")
    at = ir(abrir_app("1111"), "Estatus de Pago")
    antes = _bls(p)
    contenedores = [b.label for b in at.button if str(b.key).startswith("tbk_pagos")]
    _cerrar(at)
    c = libros.LIBRO.hoja("Pagos cerrados")
    assert sorted(_bls(c)) == ["HIS-1", "HIS-2", "HIS-5"]
    assert sorted(_bls(p) + _bls(c)) == sorted(antes), "nada se pierde ni se repite, tampoco al sincronizar"
    g = fila_de(c, "HIS-1")
    assert c.valor(g, "ADUANAS") == 500000 and c._ver(g, c.columna("ADUANAS")) == "500,000.00", "número y formato"
    assert c.valor(g, "Motivo") == "Pagado" and c.valor(fila_de(c, "HIS-5"), "Motivo") == "Sin cargos"
    assert c.valor(g, "Fecha_Cierre") == HOY().isoformat()
    assert [b.label for b in at.button if str(b.key).startswith("tbk_pagos")] == contenedores, "las cifras no cambian"
    for pin in ("1111", "2222"):
        for s in ("Estatus de Pago", "Histórico", "Analítica", "Dashboard"):
            sin_errores(ir(abrir_app(pin), s))
    assert sorted(_bls(p) + _bls(c)) == sorted(antes), "entrar de nuevo no recrea los cerrados"


def test_cerrar_deja_en_pagos_lo_que_cambio_en_el_sheet(libros):
    p = _preparar_cierre(libros)
    at = ir(abrir_app("1111"), "Estatus de Pago")
    at.toggle(key="cierre_abierto").set_value(True).run()
    p.celdas[(fila_de(p, "HIS-5"), p.columna("FLETE"))] = 900      # alguien le escribe un cargo directo en el Sheet
    at.button(key="btn_cerrar_pagos").click().run()
    sin_errores(at)
    assert "HIS-5" in _bls(p) and "HIS-5" not in _bls(libros.LIBRO.hoja("Pagos cerrados"))


@pytest.mark.parametrize("codigo,despues", [(400, False), (503, False), (503, True), (429, False)])
def test_cerrar_con_google_fallando_no_pierde_ni_duplica(libros, codigo, despues):
    p = _preparar_cierre(libros)
    at = ir(abrir_app("1111"), "Estatus de Pago")
    at.toggle(key="cierre_abierto").set_value(True).run()
    antes, original, veces = sorted(_bls(p)), libros.LIBRO.batch_update, []

    def falla_una_vez(body):
        veces.append(1)
        if len(veces) == 1:
            if despues:
                original(body)
            from fake_gspread import api_error
            raise api_error(codigo)
        return original(body)
    libros.LIBRO.batch_update = falla_una_vez
    at.button(key="btn_cerrar_pagos").click().run()
    assert not at.exception
    c = _hoja_o_nada(libros.LIBRO, "Pagos cerrados")
    assert sorted(_bls(p) + (_bls(c) if c else [])) == antes
    assert (len(_bls(c)) == 3) == (despues or codigo == 429)


@pytest.mark.parametrize("quitar", [True, False])
def test_reabrir_devuelve_el_expediente_entero(libros, quitar):
    p = _preparar_cierre(libros)
    at = ir(abrir_app("1111"), "Estatus de Pago")      # al entrar, la app iguala la Llegada con Tránsito
    f = fila_de(p, "HIS-1")
    antes = {c: p.valor(f, c) for c in sio.COLUMNAS_PAGOS}
    _cerrar(at)
    at.session_state["pago_filtro_estado"] = "cerrados"
    at.run()
    clave = next(b.key for b in at.button if str(b.key).startswith("pago_ab_reab_") and "his_1" in b.key)
    at.button(key=clave).click().run()
    if not quitar:
        next(c for c in at.checkbox if str(c.key).startswith("reab_quitar_")).set_value(False).run()
    next(b for b in at.button if str(b.key).startswith("reab_ok_")).click().run()
    sin_errores(at)
    c = libros.LIBRO.hoja("Pagos cerrados")
    assert "HIS-1" not in _bls(c) and _bls(p).count("HIS-1") == 1
    g = fila_de(p, "HIS-1")
    for col in sio.COLUMNAS_PAGOS:
        if col in ("Fecha_Actualizacion", "Actualizado_Por"):
            continue
        esperado = "" if quitar and col in ("Fecha_PagoRealizado", "Estado_Pago") else antes[col]
        assert p.valor(g, col) == esperado, col
    pagos = sio.cargar_todo()["pagos"]
    import logica
    e = logica.enriquecer_pagos(pagos, sio.cargar_todo()["activos"], sio.cargar_todo()["historico"])
    assert list(e.loc[e["BL"] == "HIS-1", "EstadoEfectivo"]) == ["Pendiente" if quitar else "Pagado"]


def test_un_cargo_tarde_a_un_cerrado_obliga_a_reabrir(libros):
    p = _preparar_cierre(libros)
    at = _cerrar(abrir_app("1111"))
    assert sio.guardar_pago("HIS-5", {"FLETE": 900})[0] is False, "no crea una segunda fila en Pagos"
    at.selectbox(key="pago_categoria_sel").set_value("Recibidos (histórico)").run()
    sel = at.selectbox(key="pago_expediente_sel")
    sel.select_index(next(i for i, o in enumerate(sel.options) if o.startswith("HIS-5"))).run()
    assert any("Pagos cerrados" in i.value for i in at.info)
    next(b for b in at.button if str(b.key).startswith("reab_ok_")).click().run()
    sin_errores(at)
    assert _bls(p).count("HIS-5") == 1 and "HIS-5" not in _bls(libros.LIBRO.hoja("Pagos cerrados"))


def test_solo_el_administrador_ve_el_cierre(libros):
    _preparar_cierre(libros)
    at = ir(abrir_app("2222"), "Estatus de Pago")
    assert not [t for t in at.toggle if t.key == "cierre_abierto"]


def test_predictor_la_barra_entra_dentro_del_bloque_de_la_pagina():
    import predictor
    pagina = "<script>{let paso=0;(async()=>{X=nuevo();pinta();})();}\n</script>"
    con = predictor.con_barra(pagina)
    assert con.index(predictor._ARRANQUE) < con.index("Cambiar partida") < con.rindex("}\n</script>")
    assert predictor.con_barra("<p>otra página</p>") == "<p>otra página</p>"


def test_puerto_muestra_el_transito_solo_al_abrir_la_fila(libros):
    at = abrir_app("1111")
    at.session_state["ir_a_categoria"] = "Puerto/Aeropuerto · Estatus"
    at.run()
    fila = next(m.value for m in at.markdown if "MON-DECL" in m.value and "<summary>" in m.value)
    fuera, dentro = fila.split("</summary>", 1)
    assert "tránsito" not in fuera.lower()
    assert "Fecha de salida" not in dentro   # MON-DECL no trae fecha de salida: no se inventa nada
    fila = next(m.value for m in at.markdown if "MON-PUERTO" in m.value and "<summary>" in m.value)
    fuera, dentro = fila.split("</summary>", 1)
    assert "En tránsito" not in fuera and "En tránsito" in dentro and "36 días" in dentro
