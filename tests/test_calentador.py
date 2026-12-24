"""v5.43: lectura caliente. Entrar tras un rato sin uso no debe esperar a Google.
Las de comportamiento fallan en la v5.42 (no existían calentador.py ni el modo background)."""
import threading
import time

import pytest
import streamlit as st

import calentador
import entrega_provisional
import ordenes
import sheets_io as sio
from conftest import abrir_app, ir, sin_errores


def test_la_version_fijada_entrega_la_copia_vencida_sin_esperar():
    # Supuesto del que depende todo: en Streamlit 1.61, refresh_mode="background" devuelve la copia
    # vencida al instante y relee aparte; después de 2×ttl, sí espera.
    llamadas = []

    @st.cache_data(ttl=1.0, show_spinner=False, refresh_mode="background")
    def lenta(x):
        llamadas.append(time.time())
        time.sleep(0.3)
        return len(llamadas)

    assert lenta(1) == 1
    time.sleep(1.1)                                    # vencida, dentro de la ventana de gracia (2×ttl)
    t = time.perf_counter()
    assert lenta(1) == 1                               # la copia vieja, sin esperar los 0.3 s
    assert time.perf_counter() - t < 0.1
    time.sleep(0.6)                                    # la relectura aparte terminó y se guardó
    assert lenta(1) == 2 and len(llamadas) == 2
    lenta.clear()


@pytest.mark.parametrize("funcion", [sio._cargar_todo_remoto, sio._cargar_taller_remoto,
                                     entrega_provisional._cargar_ep_remoto, ordenes._leer_remoto])
def test_las_lecturas_de_google_se_releen_en_segundo_plano(funcion):
    assert funcion._info.refresh_mode == "background"


def test_el_calentador_pasa_antes_de_que_venza_la_ventana():
    # Tocar cada INTERVALO garantiza que ninguna copia llegue a 2×ttl sin una relectura en marcha.
    assert calentador.INTERVALO < sio.CACHE_TTL
    assert calentador.INTERVALO < min(sio.TTL_TALLER, entrega_provisional.TTL_EP, ordenes.TTL)


@pytest.fixture
def sheets_falsos(libros, monkeypatch):
    """Lo mismo que hace harness_app para la app completa, pero para llamar funciones sueltas."""
    monkeypatch.setattr(st, "secrets", {"SHEET_ID": "falso", "TALLER_SHEET_ID": "falso-taller",
                                         "ORDENES_SHEET_ID": "falso-ordenes",
                                         "gcp_service_account": {"type": "service_account"}})
    monkeypatch.setattr(sio, "get_spreadsheet", lambda: libros.LIBRO)
    monkeypatch.setattr(sio, "get_spreadsheet_taller", lambda: libros.TALLER)
    monkeypatch.setattr(ordenes, "get_spreadsheet_ordenes", lambda: libros.ORDENES)
    return libros


def test_un_ciclo_deja_todo_en_cache_y_el_siguiente_no_lee_google(sheets_falsos):
    libros = sheets_falsos
    r = calentador.ciclo()
    assert set(r) == {"principal", "taller", "entrega_provisional", "ordenes"}
    assert all(v == "" for v in r.values()), r
    antes = (libros.LIBRO.lecturas, libros.TALLER.lecturas, libros.ORDENES.lecturas)
    calentador.ciclo()
    datos = sio.cargar_todo()                           # lo que hace la app al entrar
    assert datos["error"] is None and not datos["activos"].empty
    assert entrega_provisional.cargar_ep(datos["token"])["error"] is None
    assert ordenes.cargar(datos["token"])["error"] is None
    assert (libros.LIBRO.lecturas, libros.TALLER.lecturas, libros.ORDENES.lecturas) == antes


def test_un_fallo_de_google_no_detiene_el_ciclo(sheets_falsos, monkeypatch):
    def falla():
        raise RuntimeError("429 cuota")
    monkeypatch.setattr(sio, "_cargar_todo_remoto", falla)
    r = calentador.ciclo()
    assert "429" in r["principal"]
    assert r["entrega_provisional"] == ""               # las demás siguen


def test_el_token_cambia_solo_al_guardar_o_actualizar(sheets_falsos):
    t0 = sio.cargar_todo()["token"]
    sio._cargar_todo_remoto.clear()                     # una relectura cualquiera (p. ej. la de fondo)
    assert sio.cargar_todo()["token"] == t0
    sio.invalidar_caches()                              # lo que hacen guardar y ↻ Actualizar
    assert sio.cargar_todo()["token"] != t0


def test_en_pruebas_no_arranca_ningun_hilo():
    assert calentador.iniciar() is False
    assert not [t for t in threading.enumerate() if t.name == calentador.NOMBRE_HILO]


def test_con_servidor_arranca_un_solo_hilo_y_reemplaza_al_de_otra_carga(monkeypatch):
    monkeypatch.setattr(calentador, "_runtime_activo", lambda: True)
    monkeypatch.setattr(calentador, "ciclo", lambda: {})
    viejo_parar = threading.Event()
    viejo = threading.Thread(target=viejo_parar.wait, name=calentador.NOMBRE_HILO, daemon=True)
    viejo.parar, viejo.instancia = viejo_parar, object()
    viejo.start()
    try:
        assert calentador.iniciar() and calentador.iniciar()
        vivos = [t for t in threading.enumerate() if t.name == calentador.NOMBRE_HILO and t.is_alive()]
        viejo.join(1)
        assert not viejo.is_alive(), "el hilo de la carga anterior debe detenerse"
        assert len([t for t in vivos if t.instancia is calentador._INSTANCIA]) == 1
    finally:
        for t in threading.enumerate():
            if t.name == calentador.NOMBRE_HILO:
                t.parar.set()


def test_la_app_entra_igual_con_el_calentador(libros):
    at = abrir_app("1111")
    for s in ("Dashboard", "Estatus de Pago", "Órdenes de compra"):
        ir(at, s)
        sin_errores(at)


def test_un_fallo_de_fondo_se_avisa_solo_cuando_la_lectura_ya_vencio(sheets_falsos, monkeypatch):
    calentador.ciclo()

    def falla():
        raise RuntimeError("Google Sheets no respondió")
    real = sio._cargar_todo_remoto
    monkeypatch.setattr(sio, "_cargar_todo_remoto", falla)
    calentador.ciclo()
    assert sio._lecturas()["principal"]["fallo"] is None, "la última lectura es de hace un momento: nada que avisar"
    sio._lecturas()["principal"]["hora"] -= 200
    calentador.ciclo()
    datos = sio.cargar_todo()
    assert "no respondió" in datos["error"] and not datos["activos"].empty and not datos["vacia"]
    monkeypatch.setattr(sio, "_cargar_todo_remoto", real)
    real.clear()
    calentador.ciclo()
    assert sio.cargar_todo()["error"] is None
