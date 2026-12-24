"""Calentador de lectura (v5.43).

Problema: la app leía Google solo cuando alguien la pedía. Si nadie la usaba en los últimos 45 s,
el primero en entrar esperaba la lectura completa del Sheet (~5 s medidos en video el 2 dic 2026,
y creciendo porque Recibido y Pagos nunca se vacían).

Solución: un hilo del servidor toca cada INTERVALO segundos las lecturas cacheadas (Sheet principal,
Repuesto y Taller, Entrega Provisional y Órdenes de compra). Esas cachés usan
refresh_mode="background": pasado su ttl entregan la copia vigente y se releen en segundo plano, y
solo después de 2×ttl alguien espera a Google. Tocándolas cada 20 s nunca llegan a ese punto, así
que nadie espera a Google al entrar, aunque haya pasado un buen rato sin uso.

Respaldo: si este hilo no corre o falla, las cachés funcionan como antes (con la ventana de copia
vencida de background), y quien entre lee de Google. Nada de aquí escribe en ningún Sheet.

Reglas de este módulo:
- Solo arranca con el servidor real de Streamlit (Runtime). En las pruebas (AppTest) no arranca:
  ahí se prueba `ciclo()` directamente.
- Lee de sheets_io con getattr al usarse, no con `from sheets_io import`: tras un push, Streamlit
  Cloud puede conservar la versión VIEJA de sheets_io (OJO del 17 nov en CONTEXT.md) y un nombre
  nuevo importado aquí tumbaría el arranque.
- Tras recargar el módulo (push), el hilo viejo se detiene y arranca uno nuevo.
"""
from __future__ import annotations

import logging
import threading
import time

import streamlit as st

import sheets_io as sio

INTERVALO = 20                     # s; < CACHE_TTL (45) para no pasar nunca de 2×ttl sin releer
NOMBRE_HILO = "calentador-lectura"
_INSTANCIA = object()              # cambia con cada carga del módulo (push = módulo nuevo)
_LOG = logging.getLogger(__name__)


def _secret(nombre: str) -> bool:
    try:
        return bool(str(st.secrets.get(nombre, "") or "").strip())
    except Exception:  # noqa: BLE001
        return False


def _tareas() -> list:
    """(nombre, función) a tocar. Las secundarias se importan al usarse: un fallo de su módulo nunca
    impide calentar el Sheet principal."""
    tareas = [("principal", lambda: getattr(sio, "_cargar_todo_remoto")())]
    token = getattr(sio, "token_lectura", lambda: "")
    if _secret("TALLER_SHEET_ID"):
        tareas.append(("taller", lambda: getattr(sio, "_cargar_taller_remoto")()))

    def _ep():
        from entrega_provisional import _cargar_ep_remoto
        return _cargar_ep_remoto(str(token() or ""))
    tareas.append(("entrega_provisional", _ep))
    if _secret("ORDENES_SHEET_ID"):
        def _ordenes():
            from ordenes import _leer_remoto
            return _leer_remoto(str(token() or ""))
        tareas.append(("ordenes", _ordenes))
    return tareas


def ciclo() -> dict:
    """Una pasada: toca cada lectura cacheada. Devuelve {nombre: "" si bien, o el error}. Nunca lanza."""
    resultado = {}
    try:
        tareas = _tareas()
    except Exception as e:  # noqa: BLE001
        return {"tareas": f"{type(e).__name__}: {e}"}
    for nombre, f in tareas:
        try:
            f()
            resultado[nombre] = ""
        except Exception as e:  # noqa: BLE001 - un fallo de Google se reintenta en la próxima pasada
            resultado[nombre] = f"{type(e).__name__}: {e}"
            # Que quien entre vea la última lectura buena sin esperar los reintentos (sheets_io.con_respaldo).
            vigencia = 2 * (getattr(sio, "CACHE_TTL", 45) if nombre == "principal" else 120)
            getattr(sio, "anotar_fallo", lambda *a: None)(
                nombre, str(e) if isinstance(e, RuntimeError) else f"Google Sheets no respondió ({e}).", vigencia)
            _LOG.warning("Calentador: no se pudo leer %s: %s", nombre, e)
    return resultado


def _bucle(parar: threading.Event) -> None:
    while not parar.is_set():
        ciclo()
        parar.wait(INTERVALO)


def _runtime_activo() -> bool:
    try:
        from streamlit.runtime import Runtime
        return Runtime.exists()
    except Exception:  # noqa: BLE001
        return False


_candado = threading.Lock()


def iniciar() -> bool:
    """Arranca el hilo si no hay uno de esta misma carga del módulo. Barato: se llama en cada corrida.
    Devuelve True si quedó un hilo corriendo."""
    if not _runtime_activo():
        return False
    with _candado:
        vivos = [t for t in threading.enumerate() if t.name == NOMBRE_HILO and t.is_alive()]
        if any(getattr(t, "instancia", None) is _INSTANCIA for t in vivos):
            return True
        for t in vivos:                       # de una carga anterior del módulo: que se detenga
            parar = getattr(t, "parar", None)
            if parar is not None:
                parar.set()
        parar = threading.Event()
        hilo = threading.Thread(target=_bucle, args=(parar,), name=NOMBRE_HILO, daemon=True)
        hilo.parar = parar
        hilo.instancia = _INSTANCIA
        hilo.desde = time.time()
        hilo.start()
        return True
