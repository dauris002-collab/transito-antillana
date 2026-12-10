"""Trazabilidad y liquidación (v5.45): reglas puras, escritura y las vistas completas."""
import re
from datetime import date, timedelta

import pandas as pd
import pytest

import entrega_provisional as ep
import sheets_io as sio
import trazabilidad as tz
from conftest import abrir_app, ir, sin_errores

HOY = sio.hoy_rd
PUERTO = "Puerto/Aeropuerto · Estatus"


def _nodos(html):
    """{nombre: (estado, valor)} de la ruta tal como la dibuja trazabilidad (sin posiciones ni title)."""
    patron = (r'class="tz-nd (?:up|dn) (\w+)(?: h)?"[^>]*>.*?<i class="tz-ti">(.*?)</i>'
              r'(?:<small[^>]*>(.*?)</small>)?')
    return {nombre: (estado, (valor or "").replace(' <span class="tz-fl">⌄</span>', ""))
            for estado, nombre, valor in re.findall(patron, html)}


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
    assert _nodos(html)["Impuestos"] == ("no", ""), "gris, sin texto"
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
        nodos = _nodos(html)
        assert nodos["Entrega Provisional"] == ("ok", "") and "Impuestos" not in nodos
        assert "vence" not in html and "Pagado" not in html and "crédito" not in html, "sin texto, aunque la EP esté pagada"
        assert nodos["Adicionales"] == ("falta", "0 de 1") and "Pendiente" not in html


def test_liquidacion_de():
    assert tz.liquidacion_de({}) == (None, "")
    assert tz.liquidacion_de({"Fecha_Liquidado": float("nan")}) == (None, "")
    assert tz.liquidacion_de({"Fecha_Liquidado": "2026-11-12"}) == (date(2026, 11, 12), "")
    assert tz.liquidacion_de({"Fecha_Liquidado": "12/11/2026"}) == (date(2026, 11, 12), ""), "día/mes/año"
    assert tz.liquidacion_de({"Fecha_Liquidado": "SI"}) == (None, "SI"), "un texto suelto no liquida"
    assert _nodos(tz.html_cinta(None, None, None, None, "", date(2026, 11, 12)))["Liquidado"] == ("ok", "12/11/2026")
    assert _nodos(tz.html_cinta(None, None, None, None))["Sin liquidar"] == ("fin", "")


def test_cinta_estados_y_escape():
    cargo = {"impuestos": False, "adicionales": [("DPH", True), ("GESTION ADUANAL", False)]}
    html = tz.html_cinta(date(2026, 7, 31), date(2026, 8, 1), None, cargo)
    assert "31 jul" in html and "01 ago" in html and 'title="31/07/2026"' in html
    nodos = _nodos(html)
    assert nodos["Impuestos"] == ("falta", "") and "Pendiente" not in html
    assert nodos["Adicionales"] == ("amb", "1 de 2"), "parcial: ámbar"
    assert '<span class="ok">✓ DPH</span>' in html and '<span class="falta">○ Gestión aduanal</span>' in html
    assert nodos["Almacén"] == ("no", ""), "sin recepción: gris y sin texto"
    assert nodos["Llegada"] == ("ok", "31 jul") and nodos["Declaración"] == ("ok", "01 ago")
    assert "<i>x</i>" not in tz.html_cinta(None, None, None, None, "<i>x</i>")
    cabeza = tz.html_tarjeta("<b>", ("<i>", "", float("nan"), "Aéreos"), None, None, None, None, None)
    assert "&lt;b&gt;" in cabeza and "<i> ·" not in cabeza and "&lt;i&gt; · Aéreos</span>" in cabeza


def test_adicionales_color_y_conteo():
    def pastilla(adicionales):
        return tz.html_cinta(None, None, None, {"impuestos": True, "adicionales": adicionales})
    assert _nodos(pastilla([("DPH", False), ("HIT", False)]))["Adicionales"] == ("falta", "0 de 2")
    assert _nodos(pastilla([("DPH", True), ("HIT", True)]))["Adicionales"] == ("ok", "2 de 2")
    assert pastilla([]).count("<details") == 0 and _nodos(pastilla([]))["Adicionales"] == ("ok", ""), "sin adicionales: ✓ y nada más"
    muchos = [(c, i % 2 == 0) for i, c in enumerate(tz.CONCEPTOS_PAGO)]
    html = pastilla(muchos)
    assert html.count('class="tz-ruta"') == 1 and html.count("<details") == 1, "una sola ruta aunque haya muchos"
    assert html.count('class="tz-nd ') == 6, "seis nodos: el detalle va en el popover, no en la ruta"
    assert html.count('<span class="ok">✓ ') + html.count('<span class="falta">○ ') == len(muchos)


def test_impuestos_pagado_y_sin_adicionales():
    for cargo in (None, {"impuestos": True, "adicionales": []}):
        html = tz.html_cinta(date(2026, 7, 31), date(2026, 8, 1), None, cargo)
        assert _nodos(html)["Adicionales"] == ("ok", ""), "listo, sin mensaje de pago"
        assert _nodos(html)["Almacén"] == ("no", "")
        assert "Pendiente" not in html
    html = tz.html_cinta(None, None, None, {"impuestos": True, "adicionales": []})
    assert _nodos(html)["Impuestos"] == ("ok", "Pagado")


def test_almacen_con_fecha_o_con_destino():
    html = tz.html_cinta(None, None, date(2026, 11, 9), None)
    assert _nodos(html)["Almacén"] == ("ok", "09 nov")
    html = tz.html_cinta(None, None, None, None, "<i>x</i>")
    assert "&lt;i&gt;x&lt;/i&gt;" in html and "No entró a almacén propio" in html


def test_donde_esta_la_carga_va_en_la_primera_linea():
    est = {"aerea": True, "notas": [("18 días en aeropuerto", "mal")]}
    html = tz.html_tarjeta("BL1", ("REFLECTORES", "Aéreos"), None, date(2026, 11, 20), date(2026, 11, 30), None,
                           None, estancia=est)
    assert '<span class="mal">18 días en aeropuerto</span>' in html
    assert html.index("REFLECTORES") < html.index("18 días") < html.index('class="tz-ruta"')
    assert "sin retirar" not in html and "tz-disco" not in html, "solo el tiempo en puerto, sin disco"
    assert "18 días" not in tz.html_tarjeta("BL1", (), None, None, None, None, None), "en el Histórico no hay estancia"


def test_estatus_es_el_ultimo_nodo_y_los_avisos_van_dentro():
    html = tz.html_tarjeta("BL1", (), date(2026, 11, 12), None, None, None, None, avisos=("fechas raras",))
    assert html.index('class="tz-cuerpo"') < html.index('class="tz-ruta"') < html.index("fechas raras")
    assert _nodos(html)["Liquidado"] == ("ok", "12/11/2026") and "Sin liquidar" not in html
    sin = _nodos(tz.html_tarjeta("BL1", (), None, None, None, None, None))
    assert sin["Sin liquidar"] == ("fin", "") and list(sin)[-1] == "Sin liquidar"
    assert "tz-panel" not in html


def test_ruta_numerada_curva_y_siguiente():
    html = tz.html_cinta(date(2026, 7, 31), date(2026, 8, 1), None, None, siguiente="Almacén")
    assert html.count("<path") == 5 and html.count('<path class="h"') == 3, "verde saliendo de cada paso listo"
    assert re.findall(r"<b>(.*?)</b>", html) == ["✓", "✓", "3", "✓", "5", "6"], "círculos numerados; ✓ si está listo"
    assert html.count("Siguiente") == 1 and html.index("Siguiente") > html.index("Almacén")
    assert "Siguiente" not in tz.html_cinta(None, None, date(2026, 11, 9), None, siguiente="Almacén"), "ya recibido"
    assert "Siguiente" not in tz.html_cinta(None, None, None, None), "solo con acción disponible"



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
    assert 'class="tz-ruta"' in html and "Sin liquidar" in html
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
    assert _nodos(_md(at)).get("Liquidado") == ("ok", f"{HOY():%d/%m/%Y}")
    assert any("Liquidado" == str(v) for v in libros.LIBRO.hoja("Log").celdas.values())


def test_compras_conserva_el_diagrama_de_siempre(libros):
    at = _puerto("444444", ordenes=True)
    sin_errores(at)
    html = _md(at)
    assert 'class="tz-ruta"' not in html and "tz-nd" not in html


def test_entrega_provisional_ilegible_no_tumba_puerto(libros, monkeypatch):
    def romper(*a, **k):
        raise RuntimeError("caído")
    monkeypatch.setattr(ep, "cargar_ep", romper)
    at = _puerto()
    sin_errores(at)
    assert 'class="tz-ruta"' in _md(at)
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
    assert _nodos(_md(at.tabs[-1])).get("Liquidado") == ("ok", f"{HOY():%d/%m/%Y}")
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


# ------------------------------------------------ Histórico v5.58 (diseño «Trayecto»)
import ui_historico as uh


def test_historico_promedio_no_mediana():
    assert uh.promedio([23, 6, 8, 14, 19]) == ("14 d", 5)
    assert uh.promedio([4, 0, 1, 4, 3, None, "x"]) == ("2.4 d", 5)
    assert uh.promedio([]) == ("—", 0)


def test_historico_panel_oculta_lo_que_no_se_lleno():
    fila = {"BL": "SZES1", "Descripcion": "Generadores 400 kW ×2", "Pais_Origen": "China", "Cantidad": "",
            "Modelo_Serie": "", "CLIENTE / STOCK": "STOCK-XYZ", "Via_Transporte": ""}
    h = uh.html_panel(fila, "Sin empresa", None, date(2026, 11, 29), None, date(2026, 12, 7), None)
    assert "Cliente" not in h and "STOCK-XYZ" not in h, "Cliente / Stock no se muestra nunca"
    assert "sin dato" not in h.lower()
    for rotulo in ("Cantidad", "Empresa", "Modelo / serie", "Declaración", "en tránsito", "salida"):
        assert rotulo not in h, rotulo
    assert "Recibido en almacén" in h and "07/12/2026" in h and "llegada 29/11/2026" in h


def test_historico_panel_con_todo():
    fila = {"BL": "SZES1", "Descripcion": "Generadores", "Pais_Origen": "China", "Cantidad": "2",
            "Modelo_Serie": "H26H044312 // H26H044313", "Via_Transporte": ""}
    h = uh.html_panel(fila, "Tecnicaribe", date(2026, 8, 26), date(2026, 11, 29), date(2026, 11, 30),
                      date(2026, 12, 7), date(2026, 12, 8))
    assert "95 d en tránsito" in h and "salida 26/08/2026" in h
    assert "H26H044312<br>H26H044313" in h and "Tecnicaribe" in h and "Liquidado 08/12/2026" in h


def _abrir_fila_hist(at, bl_slug):
    [b for b in at.button if (b.key or "").startswith("hexpb_") and bl_slug in b.key][0].click().run()
    sin_errores(at)


def _periodo_anio(at):
    sel = at.selectbox(key="hist_periodo")
    anio = int([o for o in sel.options if o.startswith("Todo")][0].split()[1])
    sel.set_value(("anio", anio, 0)).run()
    sin_errores(at)


def test_historico_tabla_kpis_y_acciones_admin(libros):
    at = abrir_app("1111", "Histórico")
    sin_errores(at)
    _periodo_anio(at)
    html = _md(at.tabs[0])
    assert "Puerto → almacén · promedio" in html and "Llegada → declaración · promedio" in html
    assert "mediana" not in html.lower()
    assert 'class="hi-enc"' in html and "<span>Origen</span>" in html
    assert "Archivado HIS-1" in html and "Archivado HIS-1 · China" not in html, "el origen va en su columna"
    _abrir_fila_hist(at, "his_1")
    html = _md(at.tabs[0])
    assert "hi-panel" in html and "Cliente" not in html
    etiquetas = [str(b.label) for b in at.tabs[0].button]
    assert "Quitar de recibido y devolver" in etiquetas and "Marcar como liquidado" in etiquetas
    _abrir_fila_hist(at, "his_1")
    assert "hi-panel" not in _md(at.tabs[0]), "el mismo botón cierra la fila"


def test_historico_viewer_abre_fila_sin_acciones(libros):
    at = abrir_app("2222", "Histórico")
    sin_errores(at)
    _periodo_anio(at)
    _abrir_fila_hist(at, "his_1")
    assert "hi-panel" in _md(at.tabs[0])
    assert not [b for b in at.tabs[0].button if "devolver" in str(b.label) or "liquidado" in str(b.label).lower()]
