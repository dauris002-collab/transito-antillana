"""Entrega Provisional (v5.17): reglas puras y la vista completa sobre el Sheet falso."""
from datetime import date, timedelta

import pandas as pd

import entrega_provisional as ep
import sheets_io as sio
from conftest import abrir_app, ir, sin_errores

HOY = sio.hoy_rd


def serial(d):
    return (d - sio.EPOCH_SHEETS).days


# ------------------------------------------------------------ reglas puras
def test_dias_de_retraso_pendiente_cuenta_desde_el_vencimiento():
    h = date(2026, 11, 19)
    assert ep.dias_de_retraso(h + timedelta(days=3), None, h) is None, "antes de vencer no hay contador"
    assert ep.dias_de_retraso(h, None, h) == 0, "el día del vencimiento aún es 0"
    assert ep.dias_de_retraso(h - timedelta(days=2), None, h) == 2
    assert ep.dias_de_retraso(h - timedelta(days=42), None, h) == 42
    assert ep.dias_de_retraso(None, None, h) is None, "sin fecha límite no se cuentan días"


def test_dias_de_retraso_pagado_queda_fijo():
    lim = date(2026, 10, 1)
    assert ep.dias_de_retraso(lim, date(2026, 10, 6), date(2027, 1, 1)) == 5, "no sigue corriendo"
    assert ep.dias_de_retraso(lim, date(2026, 9, 20), date(2027, 1, 1)) == 0, "pagado antes: mínimo 0"


def test_rojo_solo_con_mas_de_dos_dias():
    assert not ep._rojo(0) and not ep._rojo(2)
    assert ep._rojo(3) and not ep._rojo(float("nan"))


def test_alias_de_encabezados_no_duplica_canonicos():
    h = ep._canonizar_encabezados(["Empresa", "Número de Declaración", "BL", "Fecha de Pago", "DOP Pendiente",
                                   "Fecha de Pagado"])
    assert h == ["Empresa", "Numero_Declaracion", "BL", "Fecha_Limite_Pago", "Monto_DOP", "Fecha_PagoRealizado"]
    # si la columna canónica ya existe, el alias queda como está
    h = ep._canonizar_encabezados(["Fecha_Limite_Pago", "Fecha de Pago"])
    assert h == ["Fecha_Limite_Pago", "Fecha de Pago"]


def _df(filas):
    d = pd.DataFrame(filas, columns=ep.COLUMNAS_EP)
    d["FilaSheet"] = range(2, len(d) + 2)
    return d


def test_enriquecer_clasifica_y_avisa():
    h = date(2026, 11, 19)
    df = _df([
        ["Tecnicaribe", "D-1", "BL-1", "GEN", 2, serial(date(2026, 7, 31)), serial(h - timedelta(days=10)), 900000, ""],
        ["Antillana", "D-1", "BL-2", "REPETIDA", 1, "", serial(h - timedelta(days=1)), "", ""],
        ["Otra SA", "D-3", "BL-3", "RARA", 1, "", "no es fecha", 50, serial(h)],
        ["", "", "", "", "", "", "", "", ""],
    ])
    out, avisos = ep.enriquecer_ep(df, h)
    assert len(out) == 3, "la fila en blanco no cuenta"
    assert out.loc[0, "Dias"] == 10 and not out.loc[0, "Pagado"]
    assert set(out["Empresa"]) == {"Antillana Comercial"}, "la empresa es siempre Antillana; la columna se ignora"
    assert out.loc[2, "Pagado"] and pd.isna(out.loc[2, "Dias"])
    texto = " | ".join(avisos)
    for esperado in ("ya está en la fila 2", "sin monto", "'no es fecha' no válida"):
        assert esperado in texto, esperado
    assert "empresa" not in texto.lower()
    assert ep.total_por_pagar(out[~out["Pagado"]]) == 900000


def test_el_nombre_del_origen_coincide_en_pagos():
    import pagos
    assert pagos._NOMBRE_EP == ep.NOMBRE_EP


# ------------------------------------------------------------ vista completa
def _ir(pin):
    at = abrir_app(pin)
    return ir(at, "Estatus de Pago")


def _datos(libros):
    h = HOY()
    filas = [ep.COLUMNAS_EP,
             ["Tecnicaribe", "D-1", "BL-A", "GENERADOR 350KW", 2, serial(h - timedelta(days=20)),
              serial(h - timedelta(days=10)), 900000, ""],
             ["Antillana Comercial", "D-2", 1300850722600962, "ALMACEN", 4, serial(date(2026, 7, 31)),
              serial(h - timedelta(days=2)), 699325.6, ""],
             ["Motor Ibérico", "D-3", "BL-C", "RODAMIENTOS", 1, "", serial(h + timedelta(days=5)), 1000, ""],
             ["Tecnicaribe", "D-4", "BL-D", "PAGADO SA", 1, "", serial(h - timedelta(days=30)), 500,
              serial(h - timedelta(days=25))]]
    libros.LIBRO.agregar(ep.NOMBRE_EP, filas)


def _html(at, pestana=1):
    """Markdown de UNA pestaña de Estatus de Pagos (0 Embarques, 1 Entrega Provisional, 2 Taller)."""
    return "\n".join(m.value for m in at.tabs[pestana].markdown)


def test_admin_crea_la_pestana_antes_de_pagos(libros):
    assert ep.NOMBRE_EP not in [h.title for h in libros.LIBRO.hojas]
    at = _ir("1111")
    sin_errores(at)
    titulos = [h.title for h in libros.LIBRO.hojas]
    assert titulos.index(ep.NOMBRE_EP) == titulos.index("Pagos") - 1, titulos
    hoja = libros.LIBRO.hoja(ep.NOMBRE_EP)
    assert [hoja.real(1, c) for c in range(1, 10)] == ep.COLUMNAS_EP
    assert any("Pestaña creada" in str(v) for v in libros.LIBRO.hoja("Log").celdas.values())
    assert "no tiene filas con datos" in " ".join(i.value for i in at.info)


def test_viewer_no_crea_nada(libros):
    antes = [h.title for h in libros.LIBRO.hojas]
    at = _ir("2222")
    sin_errores(at)
    assert [h.title for h in libros.LIBRO.hojas] == antes
    assert any("todavía no existe" in i.value for i in at.info)


def _contenedor(at, titulo, indice=1):
    """Los renglones de un contenedor de Entrega Provisional: [título, valor, pie]."""
    return next(p for p in (str(b.label).split("\n\n") for b in at.tabs[indice].button) if p[0] == titulo)


def test_vista_con_datos_pendientes_total_y_rojo(libros):
    _datos(libros)
    antes = {h.title: dict(h.celdas) for h in libros.LIBRO.hojas if h.title != "Log"}
    at = _ir("2222")
    sin_errores(at)
    html = _html(at)
    nombres = [str(b.label).split("\n\n")[0] for b in at.tabs[1].button if str(b.key).startswith("tbkep_")]
    assert nombres == ["Vencidas", "Por vencer", "Promedio de pago", "Pagadas", "Total por pagar"]
    assert _contenedor(at, "Vencidas")[1] == "2" and _contenedor(at, "Por vencer")[1] == "1"
    assert _contenedor(at, "Pagadas")[1] == "1"
    assert _contenedor(at, "Total por pagar")[1:] == ["RD$ 1,600,325.60", "3 entregas"], "suma de los 3 pendientes"
    assert html.count('tb-rojo">10 días tarde') == 2, "solo el de 10 días va en rojo (renglón de computadora y de teléfono)"
    assert 'tb-ambar">2 días tarde' in html and 'tb-rojo">2 días tarde' not in html
    assert "1300850722600962" in html and "Llegada</i><small>31 jul 2026" in html
    assert "GENERADOR 350KW" in html and "Cantidad</small>2" in html
    assert "Empresa" not in html and "Antillana Comercial" not in html, "sin columna Empresa (pedido de Dauris)"
    assert "D-4" not in html, "abre en Pendiente: el pagado no sale"
    assert html.index("D-1") < html.index("D-2") < html.index("D-3"), "más retraso arriba"
    assert {h.title: dict(h.celdas) for h in libros.LIBRO.hojas if h.title != "Log"} == antes, "viewer: cero escrituras"


def test_las_no_vencidas_se_ordenan_por_su_vencimiento(libros):
    h = HOY()
    libros.LIBRO.agregar(ep.NOMBRE_EP, [
        ep.COLUMNAS_EP,
        ["", "LEJOS", "B1", "x", 1, "", serial(h + timedelta(days=30)), 10, ""],
        ["", "SINFECHA", "B2", "x", 1, "", "", 10, ""],
        ["", "CERCA", "B3", "x", 1, "", serial(h + timedelta(days=3)), 10, ""],
        ["", "TARDE", "B4", "x", 1, "", serial(h - timedelta(days=1)), 10, ""],
    ])
    html = _html(_ir("2222"))
    assert html.index("TARDE") < html.index("CERCA") < html.index("LEJOS") < html.index("SINFECHA")


def test_contenedores_de_entrega_provisional_filtran_y_limpiar_regresa(libros):
    _datos(libros)
    at = _ir("2222")
    clic = lambda clave: next(b for b in at.tabs[1].button if str(b.key) == clave).click().run()
    clic("tbkep_rojo_vencidas")
    sin_errores(at)
    assert "D-1" in _html(at) and "D-2" in _html(at) and "D-3" not in _html(at)
    assert _contenedor(at, "Total vencido")[2] == "2 entregas"
    clic("tbkep_azul_por_vencer")
    assert "D-3" in _html(at) and "D-1" not in _html(at)
    assert _contenedor(at, "Total por vencer")[2] == "1 entrega"
    clic("tbkep_azul_por_vencer")   # tocar el activo quita el filtro
    assert _contenedor(at, "Total por pagar")[1:] == ["RD$ 1,600,325.60", "3 entregas"]
    clic("tbkep_verde_pagadas")
    sin_errores(at)
    html = _html(at)
    assert at.selectbox(key="ep_estatus").value == "Pagado" and "D-4" in html and "D-1" not in html
    assert "final h ic-dinero" in html, "Pagado va en verde en el recorrido"
    clic("ep_limpiar")
    assert at.selectbox(key="ep_estatus").value == "Pendiente" and "D-1" in _html(at) and "D-3" in _html(at)


def test_filtro_pagado_y_pendiente_por_mes(libros):
    _datos(libros)
    at = _ir("1111")
    assert [x.label for x in at.tabs[1].selectbox] == ["Estatus", "Mes de vencimiento"], "sin filtro Empresa"
    at.selectbox(key="ep_estatus").set_value("Pagado").run()
    sin_errores(at)
    html = _html(at)
    assert "D-4" in html and "D-1" not in html and "RD$ pagado" in html
    assert "RD$ pendiente" not in html, "sin pendientes en la selección no hay tabla de pendientes"

    # Con Pendiente, cada mes dice cuántas entregas PENDIENTES vencen en él
    h = HOY()
    pend = [h - timedelta(days=10), h - timedelta(days=2), h + timedelta(days=5)]
    clave = lambda d: f"{d.year}-{d.month:02d}"
    mes_d1 = clave(pend[0])
    esperados = [d for d in pend if clave(d) == mes_d1]
    at.selectbox(key="ep_estatus").set_value("Pendiente").run()
    sel = at.selectbox(key=at.session_state["ep_mes_wk"])
    assert sel.label == "Mes de vencimiento"
    etiqueta = f"{ep.MESES_ES_CORTO[int(mes_d1[5:])]} {mes_d1[:4]}, {len(esperados)}"
    assert etiqueta in list(sel.options), (etiqueta, list(sel.options))
    sel.set_value(mes_d1).run()
    sin_errores(at)
    html = _html(at)
    assert int(_contenedor(at, "Vencidas")[1]) + int(_contenedor(at, "Por vencer")[1]) == len(esperados)
    assert "D-1" in html and "D-4" not in html


def test_alias_de_columnas_en_el_sheet_se_leen(libros):
    h = HOY()
    libros.LIBRO.agregar(ep.NOMBRE_EP, [
        ["Empresa", "Número de Declaración", "BL", "Descripción", "Cantidad", "Llegada", "Fecha de Pago",
         "DOP Pendiente", "Fecha de Pagado"],
        ["Tecnicaribe", "X-1", "BL-X", "ALIAS", 1, "", serial(h - timedelta(days=5)), 123.45, ""]])
    at = _ir("1111")
    sin_errores(at)
    html = _html(at)
    assert "X-1" in html and "RD$ 123.45" in html


def test_pestana_caida_no_tumba_las_otras_pestanas(libros):
    import fake_gspread
    _datos(libros)
    libros.TALLER.values_get = lambda *a, **k: (_ for _ in ()).throw(fake_gspread.api_error(403))
    at = _ir("1111")
    sin_errores(at)
    assert any("rechazó el acceso" in e.value for e in at.error), "Taller avisa dentro de su pestaña"
    html = _html(at)
    assert "Pendientes por antigüedad" in _html(at, 0), "Embarques sigue en pie"
    assert "RD$ pendiente" in html and _contenedor(at, "Total por pagar")[2] == "3 entregas", "Entrega Provisional sigue en pie"


def test_pestanas_de_origen_en_orden_y_todas_se_dibujan_en_una_pasada(libros):
    """El cambio de origen es una pestaña del navegador (sin ida y vuelta al servidor): las tres
    vistas ya están dibujadas en la misma pasada, con Entrega Provisional debajo de Embarques."""
    _datos(libros)
    at = abrir_app("1111")
    ir(at, "Estatus de Pago")
    sin_errores(at)
    assert [t.label for t in at.tabs][:3] == ["Embarques", "Entrega Provisional", "Repuesto y Taller"]
    assert not [x for x in at.selectbox if x.label == "Origen"], "ya no hay desplegable Origen"
    assert "Pendientes por antigüedad" in _html(at, 0)                      # Embarques
    assert _contenedor(at, "Total por pagar")[2] == "3 entregas"             # Entrega Provisional
    assert "Proveedor local" in _html(at, 2) and "Pendientes por antigüedad" in _html(at, 2)      # Repuesto y Taller


def test_sin_taller_solo_dos_pestanas(libros, monkeypatch):
    at = abrir_app("1111")
    at.secrets["TALLER_SHEET_ID"] = ""
    ir(at, "Estatus de Pago")
    assert [t.label for t in at.tabs] == ["Embarques", "Entrega Provisional"]


def test_fechas_en_cualquier_forma_se_leen_igual(libros):
    """Texto dd/mm/aaaa (lo que Sheets deja como texto en configuración regional US), mes en letras,
    ISO, fecha real (serie) y año de 2 dígitos: todas dan la misma fecha y ningún aviso."""
    objetivo = date(2026, 11, 26)
    formas = ["26/11/2026", " 26/11/2026 ", "26-11-2026", "26/11/26", "26 nov 2026", "26-nov-26",
              "26 de noviembre de 2026", "2026-11-26", serial(objetivo), float(serial(objetivo)), str(serial(objetivo))]
    filas = [ep.COLUMNAS_EP] + [["Antillana Comercial", f"D-{n}", f"BL-{n}", "X", 1, f, f, 100, ""]
                                for n, f in enumerate(formas)]
    libros.LIBRO.agregar(ep.NOMBRE_EP, filas)
    df = ep.cargar_ep("t")["df"]
    out, avisos = ep.enriquecer_ep(df, HOY())
    assert set(out["Limite"]) == {objetivo} and set(out["Llegada"]) == {objetivo}, out[["Limite", "Llegada"]]
    assert not [a for a in avisos if "no válida" in a], avisos


def test_en_pantalla_dice_fecha_de_vencimiento_y_el_sheet_acepta_ese_encabezado(libros):
    _datos(libros)
    at = _ir("1111")
    html = _html(at)
    assert "<span>Vencimiento</span>" in html and "Vencimiento</i><small>" in html
    assert "Fecha de Pago" not in html and "Fecha de pago" not in html
    assert ep._canonizar_encabezados(["Fecha de Vencimiento"]) == [ep.COL_LIMITE]


def test_vencimiento_en_pantalla_como_numero_y_texto_dia_mes(libros):
    """El mes siempre en letras (02 dic 2026): con el mes en número, 12/02 se podía leer al revés."""
    assert ep._fd(date(2026, 11, 26)) == "26 nov 2026"
    filas = [ep.COLUMNAS_EP,
             ["Antillana Comercial", "D-1", "BL-1", "GRÚA", 1, "26/10/2026", "12/02/2026", 3159249.26, ""],
             ["Antillana Comercial", "D-2", "BL-2", "X", 1, "", "01/05/2027", 100, ""],
             ["Antillana Comercial", "D-3", "BL-3", "Y", 1, "", "26/11/2026", 100, ""]]
    libros.LIBRO.agregar(ep.NOMBRE_EP, filas)
    at = _ir("1111")
    sin_errores(at)
    html = _html(at)
    for esperado in ("12 feb 2026", "01 may 2027", "26 nov 2026"):
        assert esperado in html, esperado
    assert "26/11/2026" not in html and "12/02/2026" not in html


def _leer_ep(valor):
    fila = dict.fromkeys(ep.COLUMNAS_EP, "") | {ep.COL_DECLARACION: "D-1", ep.COL_LIMITE: valor, ep.COL_LLEGADA: valor,
                                                ep.COL_PAGADO: valor, "FilaSheet": 2}
    r = ep.enriquecer_ep(pd.DataFrame([fila]), HOY())[0].iloc[0]
    assert r["Limite"] == r["Llegada"] == r["Pago"]      # las tres columnas se leen con la misma regla
    return r["Limite"]


def test_la_fecha_siempre_se_lee_dia_mes_anio():
    """Regla del dueño (24 dic 2026): Entrega Provisional es día-mes-año, como el resto de la app."""
    assert _leer_ep("12/02/2026") == _leer_ep("12-02-2026") == date(2026, 2, 12)
    assert _leer_ep("01-05-2027") == date(2027, 5, 1)
    assert _leer_ep("\t 02-12-2026 ") == date(2026, 12, 2)
    assert _leer_ep("26/11/2026") == date(2026, 11, 26)
    assert _leer_ep("17/10/2026") == date(2026, 10, 17)
    assert _leer_ep("12-dic-2026") == date(2026, 12, 12)
    assert _leer_ep("2026-02-12") == date(2026, 2, 12)
    assert _leer_ep(serial(date(2026, 12, 2))) == date(2026, 12, 2)
    assert _leer_ep("") is None and _leer_ep("basura") is None
