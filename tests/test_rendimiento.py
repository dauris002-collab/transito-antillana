"""v5.35: peso del encabezado, selectores que no se deseleccionan y figuras cacheadas sin copia.
Cada prueba falla en la v5.34 y pasa en la v5.35."""
import inspect

import analitica
import ui_componentes
import ui_encabezado
from conftest import abrir_app, ir


def test_encabezado_pesa_poco(libros):
    # v5.34: ~186 KB por encabezado (logos completos en base64), tres en Estatus de Pago.
    html = ui_encabezado.encabezado_html("Estatus de Cargas", "transito", 2026, "sello")
    assert len(html.encode()) < 60_000, len(html.encode())
    assert html.count("data:image/png;base64,") == 3


def test_logo_reducido_conserva_proporcion():
    from PIL import Image
    import io
    datos = (ui_encabezado._ASSETS / "motor_iberico.png").read_bytes()
    original = Image.open(io.BytesIO(datos))
    reducido = Image.open(io.BytesIO(ui_encabezado._png_reducido(datos, 34)))
    assert reducido.height == 34 * ui_encabezado._DENSIDAD
    assert abs(reducido.width / reducido.height - original.width / original.height) < 0.02


def test_logo_ilegible_no_rompe_el_encabezado():
    assert ui_encabezado._png_reducido(b"no es un png", 34) == b"no es un png"


def test_selectores_de_seccion_y_categoria_no_se_deseleccionan(libros):
    # Sin required=True, pulsar la sección activa mandaba al Dashboard (comprobado en Chrome).
    at = abrir_app("1111")
    assert at.segmented_control(key="seccion_actual").proto.required
    ir(at, "Dashboard")
    assert at.segmented_control(key="categoria_activa").proto.required


def test_figuras_cacheadas_sin_copia():
    # st.cache_data re-crea (y re-valida) cada go.Figure al leerla de la caché: ~35 % de la corrida de
    # Analítica. Las figuras no se modifican después de leerlas, así que van en cache_resource.
    fuentes = inspect.getsource(analitica) + inspect.getsource(ui_componentes)
    assert "@st.cache_data(ttl=CACHE_TTL, show_spinner=False)\ndef _figura_" not in fuentes


def test_ruta_de_pagos_solo_iconos_y_punto_final_azul():
    # v5.38: la ruta de Pagos lleva solo los íconos (sin LLEGADA, FACTURA...); el nombre queda como
    # texto al pasar el mouse. v5.37: punto final azul de Motor Ibérico (antes gris).
    html = ui_encabezado.encabezado_html("Estatus de Pagos", "pagos", 2026, "sello")
    ruta = html[html.index('<div class="eh-ruta ancha">'):html.index('<div class="eh-titulo">')]
    assert "<b>" not in ruta and ruta.count('title="') == 4
    assert "background:#1E2B5E" in ruta and "background:#9CA3AF" not in ruta


def test_ningun_encabezado_muestra_informacion_actualizada():
    # v5.39: sin la línea «Información actualizada… / leído a las…» en ningún encabezado.
    for ruta in ("transito", "pagos", "taller"):
        html = ui_encabezado.encabezado_html("Título", ruta, 2026, "Información actualizada: 28 nov 2026")
        assert "Información actualizada" not in html and "eh-sello" not in html and "eh-dot" not in html


def test_cambiar_de_categoria_alterna_el_hueco_y_borra_la_vista_vieja(libros):
    # v5.40: al pasar de Todos a Puerto/Aeropuerto, los botones y avisos de Todos se quedaban
    # dentro de las columnas de Puerto (texto en vertical). Cada cambio de categoría pinta en el
    # otro de dos huecos y el viejo se vacía con st.empty(); filtrar dentro de la misma
    # categoría no cambia de hueco.
    at = abrir_app("1111")
    ir(at, "Dashboard")
    sc = at.segmented_control(key="categoria_activa")
    h0 = at.session_state["_hueco_categoria"]
    sc.set_value(sc.options[1]).run()
    assert at.session_state["_hueco_categoria"] == 1 - h0
    at.run()
    assert at.session_state["_hueco_categoria"] == 1 - h0, "misma categoría: mismo hueco"
    at.segmented_control(key="categoria_activa").set_value(sc.options[0]).run()
    assert at.session_state["_hueco_categoria"] == h0
    assert not at.exception


def test_pantalla_de_pin_pesa_poco():
    # v5.41: la pantalla del PIN (la primera que abre el celular) mandaba los tres logos completos en
    # base64: ~223 KB. Reducidos igual que el encabezado (v5.35): ~40 KB. Medido en Chrome: 245 -> 66 KB.
    import ui_login
    html = ui_login.html_tarjeta()
    assert len(html.encode()) < 80_000, len(html.encode())
    assert html.count("data:image/png;base64,") == 3


def test_config_comprime_el_websocket():
    import streamlit as st
    assert st.get_option("server.enableWebsocketCompression")


def test_la_bitacora_del_inicio_no_retrasa_el_dashboard(libros):
    # v5.56: «Inicio de sesión» se escribe al final de la primera corrida, ya pintado el Dashboard.
    at = abrir_app("2222")
    log = [f for f in libros.LIBRO.hoja("Log").get_all_values() if "Inicio de sesión" in f]
    assert len(log) == 1 and log[0][1] == "Viewer Prueba" and "rol=viewer" in log[0][5]
    assert "_log_inicio" not in at.session_state
    at.run()
    assert len([f for f in libros.LIBRO.hoja("Log").get_all_values() if "Inicio de sesión" in f]) == 1, "una sola vez"


def test_pagos_sin_recorridos_fila_por_fila_en_cada_pasada():
    # v5.41: iterrows y .iloc[i] arman una Serie de pandas por fila. Pagos no se vacía nunca (una fila por
    # BL histórico), así que esto crecía sin tope: con 900 expedientes, 634 -> 282 ms por pasada de
    # Estatus de Pago (admin). El resultado en pantalla es idéntico (comprobado con 6 libros al azar).
    import logica
    import pagos
    for f in (logica.enriquecer_pagos, logica.llegadas_desfasadas, logica.pagos_sin_empresa,
              logica._llegadas_confirmadas, logica._etas_activos, pagos._plan_captura,
              pagos.mostrar_dashboard_pagos, pagos._tabla_antiguedad_pendientes):
        codigo = "\n".join(linea.split("#")[0] for linea in inspect.getsource(f).splitlines())   # sin comentarios
        assert "iterrows" not in codigo and ".iloc[i]" not in codigo, f.__name__
