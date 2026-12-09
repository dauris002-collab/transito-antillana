"""Trazabilidad y liquidación (v5.45): reglas puras, escritura y las vistas completas."""
from datetime import date, timedelta

import pandas as pd
import pytest

import entrega_provisional as ep
import sheets_io as sio
import trazabilidad as tz
from conftest import abrir_app, ir, sin_errores

HOY = sio.hoy_rd
PUERTO = "Puerto/Aeropuerto · Estatus"


def _pi(clase, nombre, valor=""):
    """La píldora tal como la dibuja trazabilidad (sin atributo title)."""
    marca = "✓ " if clase == "ok" else ""
    texto = f"<small>{valor}</small>" if valor else ""
    return f'<span class="tz-pi {clase}"><b>{marca}{nombre}</b>{texto}</span>'


def test_la_columna_es_la_misma_en_los_dos_modulos():
    assert tz.COL_FECHA_LIQUIDADO == sio.COL_FECHA_LIQUIDADO
    assert tz.COL_FECHA_LIQUIDADO in sio.OPCIONALES_CATEGORIA and tz.COL_FECHA_LIQUIDADO in sio.COLUMNAS_RECIBIDO


# ------------------------------------------------------------ reglas puras
def _pagos(*filas):
    return pd.DataFrame([{**{c: "" for c in sio.COLUMNAS_PAGOS}, **f} for f in filas])


def test_cargos_cotejo_parcial():
    c = tz.cargos_por_bl(_pagos({"BL": "ab-1", "ADUANAS": "1000", "DPH": "10", "HIT": "20", "TRANSPORTE": "30",
                                 "Conceptos_Pagados": "ADUANAS, HIT"}))
    cargo = c[tz.clave_bl("AB-1")]
    assert cargo["impuestos"] is True
    assert cargo["adicionales"] == [("DPH", False), ("HIT", True), ("TRANSPORTE", False)]
    assert tz.pendientes_de(cargo) == ["DPH", "TRANSPORTE"]


def test_cargos_expediente_pagado_da_todo_por_pagado():
    for extra in ({"Estado_Pago": "Pagado"}, {"Fecha_PagoRealizado": "2026-11-01"}):
        cargo = tz.cargos_por_bl(_pagos({"BL": "X", "ADUANAS": "5", "FLETE": "7", **extra}))[tz.clave_bl("X")]
        assert cargo["impuestos"] is True and cargo["adicionales"] == [("FLETE", True)]


def test_sin_montos_no_se_afirma_nada():
    assert tz.cargos_por_bl(_pagos({"BL": "X", "Estado_Pago": "Pagado"})) == {}
    assert tz.cargos_por_bl(None) == {} and tz.pendientes_de(None) == []
    html = tz.html_cinta(date(2026, 7, 31), None, None, None)
    assert _pi("no", "Impuestos") in html, "gris, sin texto"
    assert "Sin dato" not in html and "Pagado" not in html and "Pendiente" not in html


def test_limitar_a_los_bl_en_pantalla_no_cambia_el_resultado():
    df = _pagos({"BL": "ab-1", "DPH": "1"}, {"BL": "OTRO", "HIT": "2"}, {"BL": "AB-1", "ADUANAS": "3"})
    todo = tz.cargos_por_bl(df)
    assert tz.cargos_por_bl(df, bls=["AB-1"]) == {tz.clave_bl("AB-1"): todo[tz.clave_bl("AB-1")]}
    assert tz.cargos_por_bl(df, bls=[]) == {}
    assert tz.fechas_liquidacion(pd.DataFrame({"Fecha_Liquidado": ["2026-11-12", "", "SI"]})) == [date(2026, 11, 12), None, None]
    assert tz.fechas_liquidacion(pd.DataFrame({"BL": ["a"]})) == [None]


def test_bl_repetido_en_pagos_manda_lo_pendiente():
    cargo = tz.cargos_por_bl(_pagos({"BL": "X", "DPH": "1", "Estado_Pago": "Pagado"},
                                    {"BL": "X", "DPH": "2", "ADUANAS": "3"}))[tz.clave_bl("X")]
    assert cargo["adicionales"] == [("DPH", False)] and cargo["impuestos"] is False


def test_entrega_provisional_sale_en_verde_pagada_o_no():
    pagos = _pagos({"BL": "X", "ADUANAS": "5", "DPH": "1"})
    for pagada in (False, True):
        cargo = tz.cargos_por_bl(pagos, [("X", pagada, date(2026, 12, 20))])[tz.clave_bl("X")]
        assert cargo["impuestos"] is True and cargo["ep"]
        assert tz.pendientes_de(cargo) == ["DPH"]          # los adicionales siguen su propia regla
        html = tz.html_cinta(None, None, None, cargo)
        assert _pi("ok", "Entrega Provisional") in html
        assert "Impuestos" not in html and "vence" not in html and "Pagado" not in html
        assert "<small>0 de 1</small>" in html and "Pendiente" not in html


def test_liquidacion_de():
    assert tz.liquidacion_de({}) == (None, "")
    assert tz.liquidacion_de({"Fecha_Liquidado": float("nan")}) == (None, "")
    assert tz.liquidacion_de({"Fecha_Liquidado": "2026-11-12"}) == (date(2026, 11, 12), "")
    assert tz.liquidacion_de({"Fecha_Liquidado": "12/11/2026"}) == (date(2026, 11, 12), ""), "día/mes/año"
    assert tz.liquidacion_de({"Fecha_Liquidado": "SI"}) == (None, "SI"), "un texto suelto no liquida"
    assert "12/11/2026" in tz.html_estatus(date(2026, 11, 12)) and "Sin liquidar" in tz.html_estatus(None)


def test_cinta_estados_y_escape():
    cargo = {"impuestos": False, "adicionales": [("DPH", True), ("GESTION ADUANAL", False)]}
    html = tz.html_cinta(date(2026, 7, 31), date(2026, 8, 1), None, cargo)
    assert "31 jul" in html and "01 ago" in html and 'title="31/07/2026"' in html
    assert _pi("falta", "Impuestos") in html and "Pendiente" not in html
    assert 'class="tz-pi amb"' in html and "<small>1 de 2</small>" in html, "parcial: ámbar"
    assert '<span class="ok">✓ DPH</span>' in html and '<span class="falta">○ Gestión aduanal</span>' in html
    assert _pi("no", "Almacén") in html, "sin recepción: gris y sin texto"
    assert "<i>x</i>" not in tz.html_cinta(None, None, None, None, "<i>x</i>")
    cabeza = tz.html_tarjeta("<b>", ("<i>", "", float("nan"), "Aéreos"), None, None, None, None, None)
    assert "&lt;b&gt;" in cabeza and "<i> ·" not in cabeza and "&lt;i&gt; · Aéreos</span>" in cabeza


def test_adicionales_color_y_conteo():
    def pastilla(adicionales):
        return tz.html_cinta(None, None, None, {"impuestos": True, "adicionales": adicionales})
    assert 'class="tz-pi falta"><b>Adicionales</b><small>0 de 2</small>' in pastilla([("DPH", False), ("HIT", False)])
    assert 'class="tz-pi ok"><b>✓ Adicionales</b><small>2 de 2</small>' in pastilla([("DPH", True), ("HIT", True)])
    assert pastilla([]).count("<details") == 0 and _pi("ok", "Adicionales") in pastilla([]), "sin adicionales: ✓ y nada más"
    muchos = [(c, i % 2 == 0) for i, c in enumerate(tz.CONCEPTOS_PAGO)]
    html = pastilla(muchos)
    assert html.count('class="tz-cinta"') == 1 and html.count("<details") == 1, "una sola línea aunque haya muchos"
    assert html.count('<span class="ok">✓ ') + html.count('<span class="falta">○ ') == len(muchos)


def test_impuestos_pagado_y_sin_adicionales():
    for cargo in (None, {"impuestos": True, "adicionales": []}):
        html = tz.html_cinta(date(2026, 7, 31), date(2026, 8, 1), None, cargo)
        assert _pi("ok", "Adicionales") in html, "listo, sin mensaje de pago"
        assert _pi("no", "Almacén") in html
        assert "Pendiente" not in html
    html = tz.html_cinta(None, None, None, {"impuestos": True, "adicionales": []})
    assert _pi("ok", "Impuestos", "Pagado") in html


def test_almacen_con_fecha_o_con_destino():
    html = tz.html_cinta(None, None, date(2026, 11, 9), None)
    assert "09 nov" in html and 'class="tz-pi ok"' in html
    html = tz.html_cinta(None, None, None, None, "<i>x</i>")
    assert "&lt;i&gt;x&lt;/i&gt;" in html and "No entró a almacén propio" in html


def test_donde_esta_la_carga_va_en_la_primera_linea():
    est = {"aerea": True, "notas": [("18 días en aeropuerto", "mal"), ("8 sin retirar", "ojo")]}
    html = tz.html_tarjeta("BL1", ("REFLECTORES", "Aéreos"), None, date(2026, 11, 20), date(2026, 11, 30), None,
                           None, estancia=est)
    assert '<span class="mal">18 días en aeropuerto</span>' in html and '<span class="ojo">8 sin retirar</span>' in html
    assert html.index("REFLECTORES") < html.index("18 días") < html.index('class="tz-cinta"')
    assert "tz-hito" not in html and "En aeropuerto" not in html, "ya no hay nodo «aquí está»"
    assert "18 días" not in tz.html_tarjeta("BL1", (), None, None, None, None, None), "en el Histórico no hay estancia"


def test_estatus_va_a_la_derecha_y_los_avisos_dentro():
    html = tz.html_tarjeta("BL1", (), date(2026, 11, 12), None, None, None, None, avisos=("fechas raras",))
    assert html.index('class="tz-cuerpo"') < html.index("fechas raras") < html.index('class="tz-panel si"')
    assert "Liquidado" in html and "12/11/2026" in html
    assert 'class="tz-panel no"' in tz.html_tarjeta("BL1", (), None, None, None, None, None)


# ------------------------------------------------------------ escritura
@pytest.fixture
def admin(libros, monkeypatch):
    import streamlit as st
    monkeypatch.setattr(sio, "get_spreadsheet", lambda: libros.LIBRO)
    st.session_state["rol"] = "admin"
    st.session_state["usuario"] = "Admin Prueba"
    yield libros
    st.session_state["rol"] = ""


def _fila_de(libro, hoja, bl):
    valores = libro.hoja(hoja)
    cab, i, filas = None, 1, []
    cab = []
    c = 1
    while valores.real(1, c) not in (None, ""):
        cab.append(valores.real(1, c))
        c += 1
    for i in range(2, 60):
        if str(valores.real(i, 1) or "") == bl:
            filas.append((i, {h: valores.real(i, n + 1) or "" for n, h in enumerate(cab)}))
    return filas


def test_marcar_y_quitar_en_la_categoria(admin):
    hoy = HOY()
    assert tz.fijar_liquidacion("MON-PUERTO", "Montacargas", hoy) == (True, "")
    fila = _fila_de(admin.LIBRO, "Montacargas", "MON-PUERTO")[0][1]
    assert fila["Fecha_Liquidado"] == hoy.isoformat() and fila["Actualizado_Por"] == "Admin Prueba"
    ok, mensaje = tz.fijar_liquidacion("MON-PUERTO", "Montacargas", hoy)
    assert not ok and "Ya está liquidado" in mensaje
    assert tz.fijar_liquidacion("MON-PUERTO", "Montacargas", None) == (True, "")
    assert _fila_de(admin.LIBRO, "Montacargas", "MON-PUERTO")[0][1]["Fecha_Liquidado"] == ""


def test_rechazos(admin):
    import streamlit as st
    hoy = HOY()
    for args, texto in ((("MON-PUERTO", "Montacargas", hoy + timedelta(days=1)), "futura"),
                        (("MON-PUERTO", "Montacargas", hoy - timedelta(days=30)), "anterior a la llegada"),
                        (("MON-TRANSITO", "Montacargas", hoy), "llegada confirmada"),
                        (("NO-EXISTE", "Montacargas", hoy), "NO-EXISTE")):
        ok, mensaje = tz.fijar_liquidacion(*args)
        assert not ok and texto in mensaje, (args, mensaje)
    ok, mensaje = tz.fijar_liquidacion("MON-PUERTO", "Montacargas", hoy, sello_esperado="2020-01-01 00:00:00")
    assert not ok, "sello viejo: otra persona tocó la fila"
    st.session_state["rol"] = "viewer"
    ok, mensaje = tz.fijar_liquidacion("MON-PUERTO", "Montacargas", hoy)
    assert not ok and "administrador" in mensaje
    assert "Fecha_Liquidado" not in [admin.LIBRO.hoja("Montacargas").real(1, c) for c in range(1, 25)]


def test_la_fecha_viaja_al_archivar_y_al_revertir(admin):
    hoy = HOY()
    assert tz.fijar_liquidacion("MON-DECL", "Montacargas", hoy)[0]
    sio.invalidar_caches()
    assert sio.marcar_como_recibido("MON-DECL", "Montacargas")[0]
    assert _fila_de(admin.LIBRO, "Recibido (Mes)", "MON-DECL")[0][1]["Fecha_Liquidado"] == hoy.isoformat()
    sio.invalidar_caches()
    assert sio.quitar_de_recibido("MON-DECL")[0]
    assert _fila_de(admin.LIBRO, "Montacargas", "MON-DECL")[0][1]["Fecha_Liquidado"] == hoy.isoformat()


def test_marcar_en_el_historico(admin):
    assert tz.fijar_liquidacion("HIS-1", "Recibido (Mes)", HOY())[0]
    assert _fila_de(admin.LIBRO, "Recibido (Mes)", "HIS-1")[0][1]["Fecha_Liquidado"] == HOY().isoformat()


# ------------------------------------------------------------ vistas completas
def _puerto(pin="1111", **kw):
    at = abrir_app(pin, **kw)
    at.session_state["categoria_activa"] = PUERTO
    at.run()
    return at


def _md(nodo):
    return "\n".join(m.value for m in nodo.markdown)


def test_puerto_muestra_la_trazabilidad(libros):
    at = _puerto("2222")
    sin_errores(at)
    html = _md(at)
    assert 'class="tz-cinta"' in html and "Sin liquidar" in html
    assert '<span class="falta">○ DPH</span>' in html, "MON-PUERTO debe DPH"
    assert "en puerto" in html or "en aeropuerto" in html
    assert "Duración del tránsito" not in html
    assert not [b for b in at.button if "liquidado" in str(b.label).lower()], "el viewer no marca"


def test_puerto_marcar_desde_la_app(libros):
    at = _puerto()
    boton_marcar = [b for b in at.button if str(b.label) == "Marcar como liquidado"]
    assert boton_marcar
    boton_marcar[0].click().run()
    sin_errores(at)
    assert f'<span class="tz-t">Liquidado</span><span class="tz-f">{HOY():%d/%m/%Y}' in _md(at)
    assert any("Liquidado" == str(v) for v in libros.LIBRO.hoja("Log").celdas.values())


def test_compras_conserva_el_diagrama_de_siempre(libros):
    at = _puerto("444444", ordenes=True)
    sin_errores(at)
    html = _md(at)
    assert 'class="tz-cinta"' not in html and "tz-panel" not in html


def test_entrega_provisional_ilegible_no_tumba_puerto(libros, monkeypatch):
    def romper(*a, **k):
        raise RuntimeError("caído")
    monkeypatch.setattr(ep, "cargar_ep", romper)
    at = _puerto()
    sin_errores(at)
    assert 'class="tz-cinta"' in _md(at)
    assert any("No se pudo leer Entrega Provisional" in c.value for c in at.caption)


def test_historico_pestana_liquidacion(libros):
    at = abrir_app("1111", "Histórico")
    sin_errores(at)
    assert [t.label for t in at.tabs][-1] == "Liquidación"
    pestana = at.tabs[-1]
    assert 'Sin liquidar</div><div class="kpi-value">5<' in _md(pestana)
    [b for b in pestana.button if str(b.label) == "Marcar como liquidado"][0].click().run()
    sin_errores(at)
    pestana = at.tabs[-1]
    assert 'Sin liquidar</div><div class="kpi-value">4<' in _md(pestana)
    assert 'Liquidados</div><div class="kpi-value">1<' in _md(pestana)
    at.radio(key="hist_liq_ver").set_value("Liquidados").run()
    sin_errores(at)
    assert f'<span class="tz-t">Liquidado</span><span class="tz-f">{HOY():%d/%m/%Y}' in _md(at.tabs[-1])
    [b for b in at.tabs[-1].button if str(b.label) == "Quitar liquidado"][0].click().run()
    sin_errores(at)
    assert 'Liquidados</div><div class="kpi-value">0<' in _md(at.tabs[-1])


def test_historico_viewer_ve_sin_marcar(libros):
    at = abrir_app("2222", "Histórico")
    sin_errores(at)
    assert "Sin liquidar" in _md(at.tabs[-1])
    assert not [b for b in at.tabs[-1].button if "liquidado" in str(b.label).lower()]


# ------------------------------------------------------------ Estatus de Pago
def _serial(d):
    return (d - sio.EPOCH_SHEETS).days


def test_promedio_de_pago_en_entrega_provisional(libros):
    h = HOY()
    libros.LIBRO.agregar(ep.NOMBRE_EP, [
        ep.COLUMNAS_EP,
        ["", "D-1", "A", "x", 1, _serial(h - timedelta(days=40)), _serial(h), 10, _serial(h - timedelta(days=10))],
        ["", "D-2", "B", "x", 1, _serial(h - timedelta(days=20)), _serial(h), 10, _serial(h - timedelta(days=10))],
        ["", "D-3", "C", "x", 1, "", _serial(h), 10, _serial(h)],
        ["", "D-4", "D", "x", 1, _serial(h - timedelta(days=90)), _serial(h), 10, ""],
    ])
    at = abrir_app("1111", "Estatus de Pago")
    sin_errores(at)
    html = _md(at.tabs[1])
    assert 'Tiempo promedio de pago</div><div class="n">20 d</div>' in html, "(30 + 10) / 2"


def test_promedio_sin_pagos_es_guion():
    vacio = pd.DataFrame(columns=["Pago", "Llegada"])
    assert ep.tiempo_promedio_pago(vacio) == (None, 0)
    antes = pd.DataFrame([{"Pago": date(2026, 1, 1), "Llegada": date(2026, 1, 9)}])
    assert ep.tiempo_promedio_pago(antes) == (0, 1), "pagar antes de llegar cuenta como 0"


def test_ya_no_sale_el_aviso_de_expedientes_sin_montos(libros):
    at = abrir_app("1111", "Estatus de Pago")
    sin_errores(at)
    assert not [c for c in at.caption if "sin montos" in c.value or "montos cargados" in c.value]
