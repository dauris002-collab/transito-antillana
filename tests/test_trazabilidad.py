"""Trazabilidad y liquidación (v5.45): reglas puras, escritura y las vistas completas."""
import re
from datetime import date, timedelta

import pandas as pd
import pytest

import entrega_provisional as ep
import sheets_io as sio
import trazabilidad as tz
from conftest import abrir_app, boton, ir, sin_errores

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


def _hist(pin, flujo=None):
    at = abrir_app(pin, "Histórico")
    if flujo:
        at.session_state["hist_flujo"] = flujo
        at.run()
    sin_errores(at)
    return at


def _botones(at, prefijo):
    return [b for b in at.button if (b.key or "").startswith(prefijo)]


def _confirmar_pendientes(at):
    for c in at.checkbox:
        if (c.key or "").startswith("liq_conf_"):
            c.check().run()


def _contenedor(at, titulo):
    """El número de un contenedor (ui_tablero.contenedores): el segundo renglón de su botón."""
    return next(str(b.label).split("\n\n")[1] for b in at.button if str(b.label).startswith(titulo + "\n\n"))


def _tocar(at, titulo):
    [b for b in at.button if str(b.label).startswith(titulo + "\n\n")][0].click().run()
    sin_errores(at)


def test_historico_pestana_liquidacion(libros):
    at = _hist("1111", "liq")
    assert _contenedor(at, "Sin liquidar") == "5"
    assert _md(at).count('<details class="tb-f"') == 5 and "con cotejo" not in _md(at)
    _botones(at, "hliq_")[0].click().run()
    sin_errores(at)
    assert "con cotejo" in _md(at)
    assert _contenedor(at, "Liquidados") == "0", "abrir el cotejo no escribe"
    _confirmar_pendientes(at)
    _botones(at, "liq_ok_")[0].click().run()
    sin_errores(at)
    assert _contenedor(at, "Sin liquidar") == "4" and _contenedor(at, "Liquidados") == "1"
    _tocar(at, "Liquidados")
    assert _md(at).count('<details class="tb-f"') == 1 and "tb-verde" in _md(at)
    _botones(at, "hliq_")[0].click().run()
    assert any("Liquidado el" in c.value for c in at.caption)
    _botones(at, "liq_quitar_")[0].click().run()
    sin_errores(at)
    assert _contenedor(at, "Liquidados") == "0"


def test_liquidacion_abrir_otro_embarque_cierra_el_cotejo(libros):
    at = _hist("1111", "liq")
    assert len(_botones(at, "hliq_")) == 5
    _botones(at, "hliq_")[0].click().run()
    assert len(_botones(at, "liq_cancelar_")) == 1
    _botones(at, "hliq_")[1].click().run()
    sin_errores(at)
    assert len(_botones(at, "liq_cancelar_")) == 1, "un solo cotejo abierto a la vez"
    _botones(at, "hed_")[1].click().run()
    sin_errores(at)
    assert "Fecha de recibido de" in _md(at) and not _botones(at, "liq_ok_")
    at.text_input(key="hist_liq_busca").set_value("zzz-no-existe").run()
    sin_errores(at)
    assert "No hay embarques" in _md(at)


def test_bandeja_primer_paso_que_falta():
    f = date(2026, 11, 1)
    ok = {"impuestos": True, "ep": False, "adicionales": []}
    assert uh.estado_bandeja(f, f, f, ok, False)[0] == "ok"
    assert uh.estado_bandeja(f, None, f, ok, False)[1] == "Falta declaración"
    assert uh.estado_bandeja(f, f, f, None, False)[1] == "Impuestos sin dato"
    assert uh.estado_bandeja(f, f, f, {**ok, "impuestos": False}, False)[0] == "imp"
    assert uh.estado_bandeja(f, f, f, {**ok, "adicionales": [("HIT", False)]}, False)[0] == "adi"
    assert uh.estado_bandeja(f, f, None, ok, False)[1] == "Sin fecha de almacén"
    assert uh.estado_bandeja(f, f, None, ok, True)[0] == "ok", "Venta CIF no entra a almacén"


def test_historico_viewer_ve_sin_marcar(libros):
    at = _hist("2222", "liq")
    assert "Sin liquidar" in _md(at) and _md(at).count('<details class="tb-f"') == 5
    assert not _botones(at, "hliq_") and not _botones(at, "hed_") and not _botones(at, "hrev_")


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
    promedio = next(str(b.label) for b in at.tabs[1].button if str(b.key) == "tbkep_indigo_fijo_promedio")
    assert promedio.split("\n\n") == ["Promedio de pago", "20", "días"], "(30 + 10) / 2"


def test_promedio_sin_pagos_es_guion():
    vacio = pd.DataFrame(columns=["Pago", "Llegada"])
    assert ep.tiempo_promedio_pago(vacio) == (None, 0)
    antes = pd.DataFrame([{"Pago": date(2026, 1, 1), "Llegada": date(2026, 1, 9)}])
    assert ep.tiempo_promedio_pago(antes) == (0, 1), "pagar antes de llegar cuenta como 0"


def test_ya_no_sale_el_aviso_de_expedientes_sin_montos(libros):
    at = abrir_app("1111", "Estatus de Pago")
    sin_errores(at)
    assert not [c for c in at.caption if "sin montos" in c.value or "montos cargados" in c.value]


# ------------------------------------------------ Histórico v5.59 (opción 10, ronda 5)
import ui_historico as uh


def test_historico_promedio_no_mediana():
    assert uh.promedio([23, 6, 8, 14, 19]) == ("14 d", 5)
    assert uh.promedio([4, 0, 1, 4, 3, None, "x"]) == ("2.4 d", 5)
    assert uh.promedio([]) == ("—", 0)


def test_historico_fila_sin_dato_queda_vacia():
    fila = {"BL": "SZES1", "Descripcion": "Generadores", "Pais_Origen": "", "CLIENTE / STOCK": "STOCK-XYZ"}
    sin_fechas = (None, None, None)
    h = uh.html_fila_recibido(fila, "Sin empresa", date(2026, 12, 7), None, None, None, sin_fechas)
    renglon, abierta = h.split("</summary>")
    assert "sin dato" not in h.lower() and "Sin empresa" not in h and "Sin liquidar" in renglon
    assert "STOCK-XYZ" not in renglon and "STOCK-XYZ" in abierta, "el cliente solo se ve al abrir la fila"
    h = uh.html_fila_recibido(fila, "Tecnicaribe", date(2026, 12, 7), date(2026, 12, 8), 8, None, sin_fechas)
    assert "Tecnicaribe" in h and "08 dic 2026" in h and '<b class="tb-n">8</b>' in h and "07 dic 2026" in h
    assert "&lt;i&gt;" in uh.html_fila_recibido({"BL": "<i>"}, "", None, None, None, None, sin_fechas), "todo se escapa"


def test_historico_meses_de_la_curva():
    import pandas as pd
    import vistas_admin as va
    hoy = date(2027, 2, 10)
    df = pd.DataFrame({"Anio": [2025, 2026, 2027], "Mes": [12, 7, 1]})
    assert va._meses_de_la_curva(df, 2027, hoy) == [(2026, m) for m in range(3, 13)] + [(2027, 1), (2027, 2)], "doce meses"
    assert va._meses_de_la_curva(df, 2026, hoy) == [(2026, m) for m in range(1, 13)], "un año pasado, completo"
    corto = pd.DataFrame({"Anio": [2027], "Mes": [2]})
    assert va._meses_de_la_curva(corto, 2027, hoy) == [(2027, 1), (2027, 2)], "nunca un solo punto"


def _periodo_anio(at, sfx=""):
    sel = at.selectbox(key=f"hist_periodo{sfx}")
    anio = int([o for o in sel.options if o.startswith("Todo")][0].split()[1])
    sel.set_value(("anio", anio, 0)).run()
    sin_errores(at)


def test_historico_encabezado_kpis_y_lista(libros):
    at = _hist("1111")
    _periodo_anio(at)
    html = _md(at)
    assert "Histórico de Cargas" in html and "eh-ruta" in html, "encabezado de Tránsito con logos"
    for t in ("Recibidos", "Sin liquidar", "Liquidados", "Puerto a almacén", "Llegada a declaración"):
        assert _contenedor(at, t), t
    assert "Recibidos por mes" in html and "mediana" not in html.lower()
    encabezado = html.split('class="tb-g tb-enc tb-gH"')[1].split("</div>")[0]
    assert "Archivado HIS-1" in html and "Cliente" not in encabezado


def test_historico_tocar_un_mes_de_la_curva_cambia_el_periodo(libros):
    at = _hist("1111")
    n = len(at.selectbox(key="hist_periodo").options)
    curva = [g for g in at.segmented_control if (g.key or "").startswith("tbtoque_hist")][0]
    meses = [i for i, o in enumerate(curva.options) if not o.endswith(": 0 recibidos")]
    at.session_state["hist_periodo"] = at.selectbox(key="hist_periodo").value
    curva.set_value(meses[0]).run()
    sin_errores(at)
    elegido = at.session_state["hist_periodo"]
    assert elegido[0] == "mes" and curva.options[meses[0]].startswith(sio.MESES_ES[elegido[2]])
    assert len(at.selectbox(key="hist_periodo").options) == n


def test_historico_filtro_por_bl(libros):
    at = _hist("1111")
    _periodo_anio(at)
    at.text_input(key="hist_busca").set_value("his-1").run()
    sin_errores(at)
    html = _md(at)
    assert "Archivado HIS-1" in html and "Archivado HIS-2" not in html


def _boton_fila(at, prefijo, slug):
    return [b for b in at.button if (b.key or "").startswith(prefijo) and slug in b.key][0]


def test_historico_franjas_solo_al_pulsar(libros):
    at = _hist("1111")
    _periodo_anio(at)
    assert "Revertir la recepción" not in _md(at), "la franja no sale hasta pulsar la flecha"
    _boton_fila(at, "hrev_", "his_1").click().run()
    sin_errores(at)
    assert "Revertir la recepción de HIS-1" in _md(at)
    at.button(key="btn_rev_cancelar").click().run()
    sin_errores(at)
    assert "Revertir la recepción" not in _md(at)
    _boton_fila(at, "hed_", "his_1").click().run()
    sin_errores(at)
    assert "Fecha de recibido de HIS-1" in _md(at)
    assert [d for d in at.date_input if (d.key or "").startswith("fr_alm_")]


def test_historico_cambiar_fecha_de_recibido(libros):
    at = _hist("1111")
    _periodo_anio(at)
    _boton_fila(at, "hed_", "his_1").click().run()
    nueva = HOY() - timedelta(days=1)
    [d for d in at.date_input if (d.key or "").startswith("fr_alm_")][0].set_value(nueva)
    [b for b in at.button if str(b.label) == "Guardar fecha"][0].click().run()
    sin_errores(at)
    rec = libros.LIBRO.hoja(sio.RECIBIDO_SHEET)
    fila = next(r for r in range(2, 200) if str(rec.valor(r, "BL")) == "HIS-1")
    assert rec.valor(fila, "Fecha_Almacen") == nueva.isoformat()


def test_historico_viewer_sin_acciones(libros):
    at = _hist("2222")
    _periodo_anio(at)
    assert "Archivado HIS-1" in _md(at)
    assert not [b for b in at.button if (b.key or "").startswith(("hrev_", "hed_", "hliq_"))]


# ------------------------------------------------ Histórico v5.60: liquidar con cotejo
def test_historico_html_cotejo():
    cargo = {"impuestos": False, "ep": False, "adicionales": [("FLETE", True), ("HIT", False)]}
    h = uh.html_cotejo(date(2026, 11, 1), None, None, cargo, "")
    assert '<span class="ok">Llegada <b>01/11/2026</b></span>' in h
    assert '<span class="no">Declaración</span>' in h, "lo que no se llenó queda gris y vacío"
    assert '<span class="falta">Impuestos <b>Pendiente</b></span>' in h and '<span class="ok">FLETE <b>Pagado</b></span>' in h
    assert "No entra" in uh.html_cotejo(None, None, None, None, "Venta CIF")
    assert "Entrega provisional" in uh.html_cotejo(None, None, None, {"impuestos": None, "ep": True, "adicionales": []})


def test_historico_liquidar_con_cotejo(libros):
    at = _hist("1111")
    _periodo_anio(at)
    assert "con cotejo" not in _md(at), "la franja no sale hasta pulsar el ✓"
    _boton_fila(at, "hliq_", "his_1").click().run()
    sin_errores(at)
    html = _md(at)
    assert "Liquidar HIS-1 con cotejo" in html and 'class="hi-cot"' in html
    assert not at.checkbox, "sin pendientes no pide confirmación extra"
    [b for b in at.button if str(b.label) == "Liquidar"][0].click().run()
    sin_errores(at)
    rec = libros.LIBRO.hoja(sio.RECIBIDO_SHEET)
    fila = next(r for r in range(2, 200) if str(rec.valor(r, "BL")) == "HIS-1")
    assert rec.valor(fila, "Fecha_Liquidado") == HOY().isoformat()
    assert "Liquidado" in _md(at) and "con cotejo" not in _md(at), "la franja se cierra al guardar"
    _boton_fila(at, "hliq_", "his_1").click().run()
    sin_errores(at)
    assert "Liquidación HIS-1 con cotejo" in _md(at)
    [b for b in at.button if str(b.label) == "Quitar liquidado"][0].click().run()
    sin_errores(at)
    assert not rec.valor(fila, "Fecha_Liquidado")


def test_historico_liquidar_con_pendientes_pide_confirmar(libros, monkeypatch):
    pendiente = {"impuestos": False, "ep": False, "adicionales": [("FLETE", False)]}
    monkeypatch.setattr(tz, "leer_cargos", lambda datos, bls=None: ({tz.clave_bl("HIS-2"): pendiente}, ""))
    at = _hist("1111")
    _periodo_anio(at)
    _boton_fila(at, "hliq_", "his_2").click().run()
    sin_errores(at)
    assert "Todavía figura pendiente: IMPUESTOS, FLETE" in " ".join(w.value for w in at.warning)
    liquidar = [b for b in at.button if str(b.label) == "Liquidar"][0]
    assert liquidar.disabled, "con pendientes no se liquida sin confirmar el cotejo"
    at.checkbox[0].check().run()
    [b for b in at.button if str(b.label) == "Liquidar"][0].click().run()
    sin_errores(at)
    rec = libros.LIBRO.hoja(sio.RECIBIDO_SHEET)
    fila = next(r for r in range(2, 200) if str(rec.valor(r, "BL")) == "HIS-2")
    assert rec.valor(fila, "Fecha_Liquidado") == HOY().isoformat()
    log = libros.LIBRO.hoja("Log")
    assert any("con pendientes: IMPUESTOS, FLETE" in str(log.valor(r, "Detalle")) for r in range(2, 20))


def test_historico_viewer_sin_boton_liquidar(libros):
    at = _hist("2222")
    _periodo_anio(at)
    assert not [b for b in at.button if (b.key or "").startswith("hliq_")]
