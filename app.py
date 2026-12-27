"""
Antillana Comercial - Visibilidad de embarques en tránsito
===========================================================
app.py - punto de entrada: configuración de página, sesión/login y main().

La versión vigente está en ui_componentes.VERSION_APP y el historial de cambios en
DECISIONS.md. La lógica de negocio vive en logica.py, el acceso a Google Sheets en
sheets_io.py, los componentes visuales en ui_componentes.py y los formularios y
herramientas de administración en vistas_admin.py (capas: ver CONTEXT.md).
"""

from __future__ import annotations

import hashlib
import time
from secrets import token_urlsafe

import streamlit as st

import sheets_io as _sio
from sheets_io import cargar_todo, invalidar_caches, registrar_log, taller_configurado
from ui_componentes import CUSTOM_CSS, VERSION_APP, mostrar_dashboard, selector_horizontal
from ui_encabezado import avisar_lectura, mostrar_avisos_pendientes
from ui_login import LOGIN_CSS, html_portada, html_tarjeta
from vistas_admin import (
    form_alta_manual, form_carga_masiva, form_editar, herramientas, mostrar_historico,
)
from pagos import panel_pagos
from analitica import panel_analitica


st.set_page_config(
    page_title="Antillana · Embarques en Tránsito",
    page_icon="🚢",
    layout="wide",
    initial_sidebar_state="collapsed",  # en celular la barra lateral tapaba la pantalla
)


SECCION_ORDENES = "Órdenes de compra"


def _ordenes_configurado() -> bool:
    """True si existe el secret ORDENES_SHEET_ID. Se lee aquí (sin importar ordenes.py) para que un
    fallo de ese módulo nunca impida arrancar la app."""
    try:
        return bool(str(st.secrets.get("ORDENES_SHEET_ID", "") or "").strip())
    except Exception:
        return False


def _vista_ordenes(rol: str, token: str) -> None:
    """Órdenes de compra con el mismo aislamiento de fallos que Repuesto y Taller: el módulo se importa
    al usarse y un error se muestra dentro de la sección, sin tumbar el resto."""
    try:
        from ordenes import panel_ordenes
    except Exception as e:  # noqa: BLE001
        st.error(f"La sección de Órdenes de compra no pudo cargarse: {e}")
        return
    try:
        panel_ordenes(rol, token)
    except Exception as e:  # noqa: BLE001
        st.error(f"Error en la sección de Órdenes de compra: {e}")


SECCION_PREDICTOR = "Predictor"
ROLES_PREDICTOR = ("admin", "viewer")   # muestra precios y números de DUA; no lo ven "taller" ni "compras"


def _predictor_configurado() -> bool:
    """True si existe el secret PREDICTOR_SHEET_ID. Sin importar predictor.py, igual que con Órdenes."""
    try:
        return bool(str(st.secrets.get("PREDICTOR_SHEET_ID", "") or "").strip())
    except Exception:
        return False


def _vista_predictor() -> None:
    try:
        from predictor import panel_predictor
        panel_predictor()
    except Exception as e:  # noqa: BLE001
        st.error(f"La sección Predictor no pudo cargarse: {e}")


LARGO_PIN = 6               # máximo de dígitos del PIN (los PIN de 4 dígitos ya existentes siguen valiendo)


# Vida de sesión por rol. El admin trabaja sentado en la app; el viewer (el
# presidente, gerentes) abre el link desde el celular una vez al día y volver a
# pedirle el PIN cada rato es la forma más rápida de que deje de usarla.
VIDA_SESION_MIN = {"admin": 120, "viewer": 720, "taller": 480, "compras": 480}


# ---------------------------------------------------------------------------
# ACCESO
# ---------------------------------------------------------------------------
@st.cache_resource
def _sesiones_activas() -> dict:
    """Sesiones vivas, compartidas entre todas las conexiones del servidor.
    Streamlit pierde session_state en cada recarga del navegador, así que para no
    pedir el PIN otra vez se guarda un token en la URL cuyo contenido real vive
    aquí, del lado del servidor. En la URL solo va el identificador, nunca el rol
    ni el PIN. Se vacía cuando la app se reinicia o se redespliega."""
    return {}


def _huella_cliente() -> str:
    """Huella del navegador que abrió la sesión. Sirve para que reenviar el link
    con el token (cosa que pasa: alguien comparte la URL por WhatsApp) no regale
    el acceso. Si Streamlit no expone las cabeceras, la huella queda vacía para
    todos y el comportamiento es el de antes — nunca rechaza de más."""
    try:
        cabeceras = st.context.headers or {}
        base = str(cabeceras.get("User-Agent", ""))
    except Exception:
        base = ""
    return hashlib.sha256(base.encode("utf-8", "ignore")).hexdigest()[:16]


def _purgar_sesiones(ahora: float):
    # list(...) copia el diccionario de una vez (sin ceder el turno a otro hilo): recorrerlo directo
    # fallaba con «dictionary changed size during iteration» si otra persona entraba en ese instante.
    for token in [t for t, d in list(_sesiones_activas().items()) if d["expira"] < ahora]:
        _sesiones_activas().pop(token, None)


def _vida_sesion(rol: str) -> int:
    return VIDA_SESION_MIN.get(rol, 120)


def _abrir_sesion(rol: str, nombre: str):
    ahora = time.time()
    _purgar_sesiones(ahora)
    token = token_urlsafe(18)
    _sesiones_activas()[token] = {
        "rol": rol, "nombre": nombre, "huella": _huella_cliente(),
        "expira": ahora + _vida_sesion(rol) * 60,
    }
    st.session_state.rol = rol
    st.session_state.usuario = nombre
    st.session_state.token = token
    st.query_params["s"] = token


def restaurar_sesion():
    """Al abrir la página, intenta reanudar la sesión desde el token de la URL.
    Cada recarga vuelve a correr el reloj (ventana deslizante)."""
    if "rol" in st.session_state:
        return
    token = st.query_params.get("s")
    if not token:
        return

    ahora = time.time()
    _purgar_sesiones(ahora)
    datos = _sesiones_activas().get(token)
    if not datos or datos["expira"] < ahora:
        _sesiones_activas().pop(token, None)
        st.query_params.clear()
        return
    if datos.get("huella") and datos["huella"] != _huella_cliente():
        # El token viajó a otro navegador: se ignora y se pide el PIN.
        st.query_params.clear()
        return

    datos["expira"] = ahora + _vida_sesion(datos["rol"]) * 60
    st.session_state.rol = datos["rol"]
    st.session_state.usuario = datos["nombre"]
    st.session_state.token = token


def mantener_sesion():
    """Con la sesión ya abierta, cada corrida vuelve a correr el reloj. Antes solo
    se renovaba al RECARGAR la página: quien trabajaba dos horas seguidas sin
    recargar tenía el token vencido, y a la primera reconexión del navegador
    (cambio de red, equipo en reposo) lo devolvía al PIN en mitad del trabajo,
    aunque el rótulo diga 'min de inactividad'."""
    datos = _sesiones_activas().get(st.session_state.get("token", ""))
    if datos:
        datos["expira"] = time.time() + _vida_sesion(datos["rol"]) * 60


def cerrar_sesion():
    _sesiones_activas().pop(st.session_state.get("token", ""), None)
    st.session_state.clear()
    st.query_params.clear()


def _resolver_pin(pin: str):
    """Devuelve (rol, nombre) o (None, None). Soporta PIN por persona con la
    tabla [pins] de secrets:  [pins.1234]  nombre = "Dauris"  rol = "admin".
    Si no existe, cae al esquema anterior de ADMIN_PIN / VIEWER_PIN."""
    try:
        tabla = st.secrets.get("pins", None)
    except Exception:
        tabla = None
    if tabla:
        for clave, datos in tabla.items():
            if str(pin) == str(clave):
                rol = str(datos.get("rol", "viewer")).lower()
                return (rol if rol in ("admin", "taller", "compras") else "viewer"), str(datos.get("nombre", "usuario"))
    if pin and pin == st.secrets.get("ADMIN_PIN", None):
        return "admin", "Administrador"
    if pin and pin == st.secrets.get("VIEWER_PIN", None):
        return "viewer", "Visualización"
    return None, None


def login_screen():
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    st.markdown(LOGIN_CSS, unsafe_allow_html=True)

    izq, centro = st.columns([1.5, 1], gap="large", vertical_alignment="center")
    with izq:
        st.markdown(html_portada(), unsafe_allow_html=True)
    with centro:
        with st.container(key="login_card"):
            st.markdown(html_tarjeta(), unsafe_allow_html=True)
            # El PIN va dentro de un st.form a propósito: con un text_input suelto +
            # st.button, presionar Enter solo dispara un rerun y el botón nunca queda
            # "pulsado". Dentro de un formulario, Enter equivale a pulsar el submit —
            # que en celular es la diferencia entre entrar y quedarse trancado.
            with st.form("form_login", clear_on_submit=True, border=False):
                pin = st.text_input("PIN", type="password", max_chars=LARGO_PIN,
                                    placeholder="•" * LARGO_PIN)
                entrar = st.form_submit_button("Entrar", type="primary", width="stretch")

    if not entrar:
        return

    rol, nombre = _resolver_pin(pin)
    if rol:
        _abrir_sesion(rol, nombre)
        # v5.56: la bitácora se escribe al final de la primera corrida ya dentro (ver main): antes esta
        # escritura a Google (~0,3-1 s) se hacía aquí y retrasaba que apareciera el Dashboard.
        st.session_state["_log_inicio"] = f"rol={rol}"
        st.rerun()
        return

    # Sin bloqueo por intentos fallidos (pedido expreso: fallar el PIN
    # simplemente no deja entrar, sin el castigo de 15 minutos). Lo único que
    # se queda es este freno de 1 segundo por intento fallido — imperceptible
    # para una persona, pero estira probar los 10,000 PINs posibles a horas
    # en vez de minutos.
    time.sleep(1.0)
    with centro:
        st.error("PIN incorrecto.")


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------
def _iniciar_calentador() -> None:
    """v5.43: mantiene la lectura de Google caliente en el servidor (ver calentador.py). Importado al
    usarse y sin dejar escapar nada: si falla, la app lee como antes."""
    try:
        import calentador
        calentador.iniciar()
    except Exception:  # noqa: BLE001
        pass


def main():
    _iniciar_calentador()
    restaurar_sesion()

    if "rol" not in st.session_state:
        login_screen()
        return
    mantener_sesion()

    with st.spinner("Leyendo los embarques…"):
        datos = cargar_todo()
    st.session_state["_recien_leido"] = True   # ver ui_componentes.lectura_vigente

    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    es_admin = st.session_state.rol == "admin"
    secciones = (["Dashboard", "Analítica", "Agregar", "Editar", "Carga masiva", "Histórico",
                  "Estatus de Pago", "Herramientas"]
                 if es_admin else ["Dashboard", "Analítica", "Histórico", "Estatus de Pago"])
    # El rol "compras" (analistas de compras internacionales) solo ve Dashboard y Órdenes de compra: nunca los pagos,
    # tampoco si falta el secret ORDENES_SHEET_ID (Sheet aparte), sin el cual esa sección no aparece.
    if st.session_state.rol == "compras":
        secciones = ["Dashboard"]
    if _ordenes_configurado():
        i = secciones.index("Herramientas") if es_admin else len(secciones)
        secciones = secciones[:i] + [SECCION_ORDENES] + secciones[i:]
    if st.session_state.rol in ROLES_PREDICTOR and _predictor_configurado():
        i = secciones.index("Herramientas") if es_admin else len(secciones)
        secciones = secciones[:i] + [SECCION_PREDICTOR] + secciones[i:]
    # Taller (Sheet aparte) vive dentro de Estatus de Pago, como opción del filtro
    # "Origen", y solo si existe el secret TALLER_SHEET_ID. El rol "taller" ve el resto
    # como viewer (es_admin False) y solo escribe en Taller; el admin también.
    taller_escribe = (st.session_state.rol in ("admin", "taller")) if taller_configurado() else None

    # Navegación con estado propio en vez de st.tabs: además de no ejecutar el
    # cuerpo de todas las secciones en cada rerun, permite saltar por código
    # (el KPI de recibidas lleva al histórico; "Editar" se abre desde el dashboard).
    destino = st.session_state.pop("seccion", None)
    if destino in secciones:
        st.session_state["seccion_actual"] = destino
    if st.session_state.get("seccion_actual") not in secciones:
        st.session_state["seccion_actual"] = "Dashboard"

    with st.sidebar:
        st.markdown(f"**{st.session_state.get('usuario', 'Usuario')}**")
        st.caption("Administrador" if es_admin else
                   "Repuesto y Taller · edita solo esa sección" if st.session_state.rol == "taller"
                   else "Compras · edita solo Órdenes de compra" if st.session_state.rol == "compras"
                   else "Solo visualización")
        st.write("")
        if st.button("Actualizar datos", width="stretch"):
            invalidar_caches()
            st.rerun()
        st.caption(f"Última lectura: {datos['hora'].strftime('%H:%M:%S')}")
        st.caption(f"Sesión recordada {_vida_sesion(st.session_state.rol)} min de inactividad")
        st.write("")
        if st.button("Cerrar sesión", width="stretch"):
            cerrar_sesion()
            st.rerun()
        st.caption(f"v{VERSION_APP}")

    # La barra lateral llega colapsada en celular: el botón de actualizar tiene
    # que estar también aquí arriba, o desde el teléfono no hay forma de refrescar
    # sin recargar la página entera.
    ROTULO_SECCION = {"Dashboard": "Tránsito"}
    with st.container(key="barra_secciones", horizontal=True, vertical_alignment="center"):
        if len(secciones) > 1:
            # v5.57: la sección se llama «Tránsito» en pantalla; la clave interna sigue siendo
            # "Dashboard" para no cambiar los saltos por código ni las pruebas (DECISIONS #63).
            seccion = selector_horizontal("Sección", secciones, key="seccion_actual",
                                          formato=lambda s: ROTULO_SECCION.get(s, s))
        else:
            seccion = secciones[0]
        if st.button("↻ Actualizar", key="refrescar_top"):
            invalidar_caches()
            st.rerun()
    mostrar_avisos_pendientes()
    # v5.42: si la bitácora no se puede escribir, el administrador lo ve (antes fallaba en silencio).
    aviso_bitacora = st.empty()
    if es_admin:
        _avisar_bitacora(aviso_bitacora)
    if datos["error"]:
        # El detalle técnico, solo al administrador.
        avisar_lectura(datos["error"] if es_admin else "No se pudieron leer los datos más recientes.",
                       None if datos["vacia"] else datos["hora"])

    # Al cambiar de sección, la pantalla anterior desaparece de una vez en vez de
    # quedarse atenuada y mezclarse con la nueva mientras carga. Streamlit conserva
    # lo que había en una posición hasta que llega su reemplazo, así que la sección
    # nueva se pinta en el OTRO de dos huecos fijos y el que tenía la vieja recibe un
    # st.empty(), que la borra entera de inmediato. Dentro de la misma sección
    # (filtros, botones) el hueco no cambia y todo se reemplaza como siempre, sin
    # dejar la pantalla en blanco a cada clic.
    hueco = st.session_state.get("_hueco_seccion", 0)
    if st.session_state.get("_seccion_pintada", seccion) != seccion:
        hueco = 1 - hueco
        if seccion == "Estatus de Pago":   # al entrar, sus tres pestañas abren en Pendiente (v6.4); ↻ Actualizar no lo toca
            for clave in ("pago_filtro_estado", "taller_estatus", "taller_estatus_ult", "ep_estatus", "ep_estatus_ult", "ep_vence"):
                st.session_state.pop(clave, None)
    st.session_state["_hueco_seccion"] = hueco
    st.session_state["_seccion_pintada"] = seccion
    cuerpo = None
    for i in (0, 1):
        if i == hueco:
            cuerpo = st.container()
        else:
            st.empty()

    try:
        _pintar_seccion(cuerpo, seccion, datos, es_admin, taller_escribe)
    finally:
        # Lo último de la corrida, con la pantalla ya pintada: el navegador recibe cada elemento al crearse.
        detalle = st.session_state.pop("_log_inicio", None)
        if detalle:
            registrar_log("Inicio de sesión", detalle=detalle)
            if es_admin:
                _avisar_bitacora(aviso_bitacora)   # el aviso de arriba refleja esta escritura


def _avisar_bitacora(hueco) -> None:
    if getattr(_sio, "estado_bitacora", lambda: {})().get("error"):
        hueco.warning("La bitácora no se está guardando. Detalle en Herramientas → Bitácora.")
    else:
        hueco.empty()


# Con Google caído y sin ninguna lectura previa, estas secciones no tienen nada que mostrar. Las demás leen
# además otros Sheets o sirven para arreglar el problema.
SECCIONES_DEL_SHEET = ("Dashboard", "Analítica", "Agregar", "Editar", "Carga masiva", "Histórico")


def _pintar_seccion(cuerpo, seccion: str, datos: dict, es_admin: bool, taller_escribe) -> None:
    if datos["vacia"] and seccion in SECCIONES_DEL_SHEET:
        return
    with cuerpo:
        if seccion == "Dashboard":
            mostrar_dashboard(datos)
        elif seccion == "Analítica":
            panel_analitica(datos)
        elif seccion in ("Agregar", "Editar", "Carga masiva", "Herramientas"):
            with st.container(key="tbadm"):   # títulos, textos y botones centrados (v6.6): el CSS va por esta clave
                {"Agregar": form_alta_manual, "Editar": form_editar, "Carga masiva": form_carga_masiva,
                 "Herramientas": herramientas}[seccion](datos)
        elif seccion == "Histórico":
            mostrar_historico(datos, "admin" if es_admin else "viewer")
        elif seccion == "Estatus de Pago":
            panel_pagos(datos, es_admin, taller_escribe)
        elif seccion == SECCION_ORDENES:
            _vista_ordenes(st.session_state.rol, str(datos.get("token") or datos.get("hora") or ""))
        elif seccion == SECCION_PREDICTOR:
            _vista_predictor()


if __name__ == "__main__":
    main()
