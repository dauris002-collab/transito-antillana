"""
vistas_admin.py — Formularios y herramientas de administración de Antillana Comercial.

Alta manual, edición, carga masiva, histórico y el panel de Herramientas
(normalización de fechas, salud de los datos, respaldo, bitácora). Usa
Streamlit e importa de sheets_io.py, logica.py y ui_componentes.py.
"""

from __future__ import annotations

import hashlib
import io
import threading
from datetime import date

import gspread
import pandas as pd
import streamlit as st

import sheets_io as _sio
from sheets_io import (
    CATEGORIAS, COL_ACTUALIZACION, COL_BL, COL_CANT, COL_CLIENTE_STOCK, COL_DESC,
    COL_EE, COL_EMPRESA_EMBARQUE, COL_ETA, COL_FECHA_ALMACEN, COL_FECHA_DECLARACION,
    COL_FECHA_LLEGADA_PUERTO, COL_FECHA_SALIDA, COL_LLEGO, COL_MODELO, COL_OC,
    COL_PAIS, COL_VIA, MESES_ES, MESES_ES_CORTO, NO_ESPECIFICADO,
    REQUIRED_COLUMNS, TTL_CALCULO, VIA_AEREA, VIA_MARITIMA,
    COLUMNAS_LOG, LOG_SHEET, _codigo_api, _df_desde_valores, get_worksheet,
    _con_reintento, _norm, _norm_encabezado, _refrescar_estructura, _validar_orden_flujo,
    actualizar_embarque, ahora_rd, append_row, append_rows_bulk, es_llego_si,
    corregir_fechas_recibido, get_spreadsheet, hoy_rd, invalidar_caches, normalizar_etas,
    parsear_fecha, quitar_de_recibido, registrar_log, sincronizar_pagos_con_transito,
    sla_etapas, validar_eta_confirmado, RECIBIDO_SHEET,
)
from logica import (
    CATEGORIAS_CON_CLIENTE_STOCK, CATEGORIAS_CON_MODELO, CATEGORIAS_CON_OC_EE,
    EMPRESA_POR_CATEGORIA, EMPRESAS_POR_CATEGORIA_FILA,
    EST_SIN_FECHA, ETIQUETA_CORTA_ETAPA, _columna_fechas, _etiquetas_desambiguadas,
    analizar_eta, canonizar_empresa, clave_bl, clave_fila, empresa_de_embarque, es_aereo, esc,
)
from ui_componentes import (
    VERSION_APP, _al_dia, _df_a_excel, _enriquecer_cacheado, paises_legibles, selector_horizontal,
)
from ui_encabezado import avisar_tras_recarga, encabezado_html, limpiar_filtro, selectbox_sincronizado, valor_previo
import trazabilidad as tz
import ui_historico as uh
import ui_tablero as tb


def _titulo(texto: str) -> None:
    """El mismo encabezado que las demás secciones."""
    st.markdown(encabezado_html(texto, "transito", hoy_rd().year), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# ALTA MANUAL
# ---------------------------------------------------------------------------
def _bls_existentes(datos: dict) -> set:
    """Llaves (clave_bl) de todo lo activo y lo archivado. Con el texto exacto, «abc-1» entraba aunque ya
    existiera «ABC-1»: dos embarques en Tránsito y un solo expediente en Pagos."""
    return {clave_bl(b) for d in (datos["activos"], datos["historico"]) if not d.empty for b in d[COL_BL]} - {""}


def form_alta_manual(datos: dict):
    _titulo("Agregar Embarque")
    # La Categoría vive FUERA del form: así, al elegirla, la app puede mostrar
    # solo los campos que esa categoría usa de verdad (dentro de un st.form los
    # demás widgets no reaccionan hasta el submit). No todas traen Modelo/Serie,
    # ni OC/EE, y pedir campos que nadie llena solo genera
    # columnas vacías en el Sheet.
    categoria = st.selectbox("Categoría", CATEGORIAS, key="alta_categoria")
    con_oc_ee = categoria in CATEGORIAS_CON_OC_EE
    con_modelo = categoria in CATEGORIAS_CON_MODELO
    con_cliente = categoria in CATEGORIAS_CON_CLIENTE_STOCK
    opciones_empresa = EMPRESAS_POR_CATEGORIA_FILA.get(categoria)
    opciones_via = [VIA_MARITIMA, VIA_AEREA]
    indice_via_defecto = opciones_via.index(VIA_AEREA) if categoria == "Aéreos" else 0

    with st.form("form_embarque", clear_on_submit=True):
        c1, c2 = st.columns(2)
        bl = c1.text_input("BL *")
        descripcion = c2.text_input("Descripción del producto *")
        c3, c4 = st.columns(2)
        modelo = c3.text_input("Modelo o serie") if con_modelo else ""
        cantidad = c4.text_input("Cantidad", placeholder="Ej.: 4 unidades, 2 pallets, 113 bultos")
        c5, c6 = st.columns(2)
        pais = c5.text_input("País de origen")
        via = c6.selectbox("Vía", opciones_via, index=indice_via_defecto,
                           help="Decide si el flujo de llegada dice 'Llegada a Puerto' o "
                                "'Llegada al Aeropuerto'. Se puede cambiar sin importar la categoría.")
        eta = st.date_input("Llegada (ETA)", value=hoy_rd(), format="DD/MM/YYYY")
        oc = ee = ""
        if con_oc_ee:
            c7, c8 = st.columns(2)
            oc = c7.text_input("OC")
            ee = c8.text_input("EE")
        cliente = st.text_input("Cliente") if con_cliente else ""
        empresa = ""
        if opciones_empresa:
            empresa = st.selectbox("Empresa", ["— Sin asignar —", *opciones_empresa])
            empresa = "" if empresa.startswith("—") else empresa
        elif categoria in EMPRESA_POR_CATEGORIA:
            st.caption(f"Empresa: {EMPRESA_POR_CATEGORIA[categoria]} (la define la categoría).")
        salida = st.date_input("Fecha de salida (opcional)", value=None, format="DD/MM/YYYY",
                               help="Si no la sabes, déjala vacía y agrégala después desde 'Editar'.")
        st.caption("El embarque entra sin confirmar. Cuando llegue, se confirma desde el tablero: "
                   "ahí el ETA pasa a valer como fecha de llegada.")
        enviado = st.form_submit_button("Guardar embarque", type="primary")

    if not enviado:
        return

    if not bl.strip() or not descripcion.strip():
        st.error("BL y Descripción son obligatorios.")
        return
    if clave_bl(bl) in _bls_existentes(datos):
        st.error(f"Ya existe un embarque con el BL '{bl.strip()}' (activo o en el histórico). "
                 "Si es un embarque parcial del mismo BL, agrégale un sufijo (por ejemplo "
                 f"'{bl.strip()}-2') para poder distinguirlos.")
        return
    if salida and salida > eta:
        st.error("La fecha de salida no puede ser posterior al ETA.")
        return

    datos_nuevos = {
        COL_BL: bl.strip(),
        COL_DESC: descripcion.strip(),
        COL_CANT: cantidad.strip(),
        COL_PAIS: pais.strip(),
        COL_VIA: via,
        COL_ETA: eta.isoformat(),
    }
    if con_modelo and modelo.strip():
        datos_nuevos[COL_MODELO] = modelo.strip()
    if salida:
        datos_nuevos[COL_FECHA_SALIDA] = salida.isoformat()
    if con_oc_ee:
        if oc.strip():
            datos_nuevos[COL_OC] = oc.strip()
        if ee.strip():
            datos_nuevos[COL_EE] = ee.strip()
    if con_cliente and cliente.strip():
        datos_nuevos[COL_CLIENTE_STOCK] = cliente.strip()
    if empresa:
        datos_nuevos[COL_EMPRESA_EMBARQUE] = empresa

    ok, mensaje = append_row(datos_nuevos, categoria)
    if ok:
        registrar_log("Alta manual", bl.strip(), categoria, f"ETA {eta.isoformat()}")
        invalidar_caches()
        # Antes, el expediente solo aparecía en Pagos cuando un admin abría esa
        # pestaña (sincronizar_pagos_con_transito se llamaba ahí, y en ningún
        # otro lado). Ahora se refleja al toque, en el mismo momento en que se
        # crea el embarque en tránsito -- sin esperar a que alguien entre a Pagos.
        fila_nueva = pd.DataFrame([{
            COL_BL: datos_nuevos[COL_BL],
            COL_DESC: datos_nuevos[COL_DESC],
            COL_CANT: datos_nuevos.get(COL_CANT, ""),
            COL_ETA: datos_nuevos[COL_ETA],
            "Categoria": categoria,
            COL_EMPRESA_EMBARQUE: datos_nuevos.get(COL_EMPRESA_EMBARQUE, ""),
        }])
        ok_pago, msg_pago = sincronizar_pagos_con_transito(fila_nueva, pd.DataFrame())
        if not ok_pago:
            avisar_tras_recarga(f"El embarque se guardó, pero no se pudo reflejar en Pagos automáticamente "
                                f"({msg_pago}). Se sincronizará solo la próxima vez que alguien abra esa pestaña.",
                                "aviso")
        invalidar_caches()   # otra vez: la lectura de fondo pudo pasar antes de crear la fila de Pagos
        avisar_tras_recarga(f"Embarque {bl.strip()} guardado en '{categoria}'.")
        st.rerun()
    else:
        st.error(mensaje)


# ---------------------------------------------------------------------------
# EDICIÓN
# ---------------------------------------------------------------------------
def _pagos_sigue_al_bl(datos: dict, viejo: str, nuevo: str) -> str:
    """Al corregir un BL, su expediente de Pagos cambia con él. Antes se quedaba con el BL viejo: los montos perdían
    la llegada y los días sin pagar, y la sincronización creaba otra fila vacía con el BL nuevo (v7.3).
    Devuelve un aviso si no se pudo, o "". No toca nada si otro embarque (un parcial) sigue usando el BL viejo."""
    clave = clave_bl(viejo)
    if clave_bl(nuevo) == clave:
        return ""
    usos = sum(clave_bl(b) == clave for d in (datos["activos"], datos["historico"]) if not d.empty for b in d[COL_BL])
    renombrar = getattr(_sio, "renombrar_bl_pagos", None)   # tras un push, Cloud puede tener la versión anterior de sheets_io
    if usos > 1 or renombrar is None:
        return ""
    ok, mensaje = renombrar(viejo, nuevo)
    if ok and mensaje:
        registrar_log("BL corregido en Pagos", nuevo, "", mensaje)
    return "" if ok else f"El BL cambió en Tránsito, pero no en Pagos: {mensaje}"


def form_editar(datos: dict):
    _titulo("Editar Embarque")
    df = datos["activos"]
    if df.empty:
        st.info("No hay embarques cargados.")
        return

    con_bl = df[df[COL_BL].astype(str).str.strip() != ""].reset_index(drop=True)
    if con_bl.empty:
        st.info("No hay embarques con BL asignado.")
        return

    opciones = _etiquetas_desambiguadas(con_bl, largo_desc=40)
    indice_default = 0
    preseleccion = st.session_state.pop("editar_bl", None)
    fila_preseleccion = st.session_state.pop("editar_fila", None)
    if preseleccion:
        for i, r in con_bl.iterrows():
            mismo_bl = str(r[COL_BL]).strip() == preseleccion
            misma_fila = (not fila_preseleccion) or str(r.get("FilaSheet")) == str(fila_preseleccion)
            if mismo_bl and misma_fila:
                indice_default = int(i)
                break

    elegido = st.selectbox("Embarque a editar", opciones, index=indice_default, key="sel_editar")
    fila = con_bl.iloc[opciones.index(elegido)]
    categoria = fila["Categoria"]
    bl_original = str(fila[COL_BL]).strip()
    n_fila = fila.get("FilaSheet")
    # None si el ETA del Sheet está vacío o no se puede leer. Antes se rellenaba con
    # HOY: editar cualquier otro campo de un embarque 'sin fecha válida' le grababa
    # como ETA el día de la edición, sin que nadie lo hubiera elegido.
    eta_actual = parsear_fecha(fila[COL_ETA])
    eta_crudo = str(fila[COL_ETA] or "").strip()
    salida_actual = parsear_fecha(fila.get(COL_FECHA_SALIDA, ""))
    sello = str(fila.get(COL_ACTUALIZACION, "")).strip()
    llego_actual = str(fila.get(COL_LLEGO, "") or "").strip()
    confirmado = es_llego_si(llego_actual)
    con_oc_ee = categoria in CATEGORIAS_CON_OC_EE
    con_modelo = categoria in CATEGORIAS_CON_MODELO
    con_cliente = categoria in CATEGORIAS_CON_CLIENTE_STOCK
    opciones_empresa = EMPRESAS_POR_CATEGORIA_FILA.get(categoria)
    # Con el mismo criterio que el resto de la app. Comparar el texto exacto hacía que un «AEREO» escrito a mano, o una
    # vía vacía en Aéreos, saliera como Marítimo, y guardar cualquier otro campo lo escribía así en el Sheet (v7.3).
    via_cruda = str(fila.get(COL_VIA, "") or "").strip()
    via_actual = VIA_AEREA if es_aereo(via_cruda) or (not via_cruda and categoria == "Aéreos") else VIA_MARITIMA
    # "Sin especificar" es la etiqueta que la app le pone a un país vacío, no un
    # dato: si se dejaba en el campo, guardar cualquier otro cambio escribía ese
    # texto en la celda del Sheet.
    pais_actual = "" if str(fila[COL_PAIS]).strip() == NO_ESPECIFICADO else str(fila[COL_PAIS])
    # Clave propia por embarque (pestaña + fila + lo que hoy dice el Sheet). Sin
    # clave, Streamlit identifica cada campo por su etiqueta y su valor inicial:
    # dos embarques con el mismo país (o la misma cantidad, vía, fecha…) compartían
    # el campo, y lo tecleado sin guardar en uno aparecía puesto en el otro.
    huella = hashlib.md5("|".join(str(v) for v in (
        bl_original, fila[COL_DESC], fila.get(COL_MODELO, ""), fila[COL_CANT], fila[COL_PAIS], via_actual,
        fila[COL_ETA], fila.get(COL_FECHA_SALIDA, ""), fila.get(COL_OC, ""), fila.get(COL_EE, ""),
        fila.get(COL_CLIENTE_STOCK, ""), fila.get(COL_EMPRESA_EMBARQUE, ""), sello,
    )).encode("utf-8")).hexdigest()[:8]
    k = f"ed_{{}}_{_norm(categoria)}_{n_fila}_{huella}".format

    if confirmado:
        st.info("Este embarque tiene la llegada confirmada, así que su ETA **es** la fecha de "
                "llegada a puerto: cambiarlo cambia los días en puerto. No puede quedar en el "
                "futuro ni después de la declaración.")

    with st.form("form_editar"):
        c0, c1 = st.columns(2)
        bl_nuevo = c0.text_input("BL", value=bl_original, key=k("bl"),
                                 help="Solo cámbialo si venía mal escrito. Es el identificador del embarque.")
        descripcion = c1.text_input("Descripción", value=str(fila[COL_DESC]), key=k("desc"))
        c2, c3 = st.columns(2)
        modelo = (c2.text_input("Modelo o serie", value=str(fila.get(COL_MODELO, "")), key=k("modelo"))
                  if con_modelo else "")
        cantidad = c3.text_input("Cantidad", value=str(fila[COL_CANT]), key=k("cant"))
        c4, c5 = st.columns(2)
        pais = c4.text_input("País de origen", value=pais_actual, key=k("pais"))
        via = c5.selectbox("Vía", [VIA_MARITIMA, VIA_AEREA],
                           index=[VIA_MARITIMA, VIA_AEREA].index(via_actual), key=k("via"),
                           help="Decide si el flujo dice 'Llegada a Puerto' o 'Llegada al Aeropuerto'.")
        eta = st.date_input("Llegada (ETA)", value=eta_actual, format="DD/MM/YYYY", key=k("eta"))
        if eta_actual is None:
            st.caption(f"El ETA del Sheet está {'vacío' if not eta_crudo else 'escrito como «' + eta_crudo + '», que la app no puede leer'}. "
                       "Elige la fecha correcta; si lo dejas en blanco, se conserva como está.")
        salida = st.date_input("Fecha de salida", value=salida_actual, format="DD/MM/YYYY", key=k("salida"))
        oc = ee = ""
        if con_oc_ee:
            c6, c7 = st.columns(2)
            oc = c6.text_input("OC", value=str(fila.get(COL_OC, "")), key=k("oc"))
            ee = c7.text_input("EE", value=str(fila.get(COL_EE, "")), key=k("ee"))
        cliente = (st.text_input("Cliente", value=str(fila.get(COL_CLIENTE_STOCK, "")), key=k("cliente"))
                   if con_cliente else "")
        empresa = ""
        if opciones_empresa:
            # Si el Sheet trae un texto que no es ninguna empresa válida, se ofrece
            # tal cual como opción para que guardar otra cosa no lo borre en silencio.
            actual_crudo = str(fila.get(COL_EMPRESA_EMBARQUE, "") or "").strip()
            actual = canonizar_empresa(actual_crudo)
            lista = ["— Sin asignar —", *opciones_empresa]
            if actual_crudo and actual is None:
                lista.append(actual_crudo)
            elif actual and actual not in lista:
                lista.append(actual)
            seleccion_actual = (actual if actual
                                else actual_crudo if (actual_crudo and actual is None)
                                else "— Sin asignar —")
            empresa = st.selectbox("Empresa", lista, index=lista.index(seleccion_actual), key=k("empresa"))
            empresa = "" if empresa.startswith("—") else empresa
        elif categoria in EMPRESA_POR_CATEGORIA:
            st.caption(f"Empresa: {EMPRESA_POR_CATEGORIA[categoria]} (la define la categoría).")
        st.caption(f"Fila {n_fila} de '{categoria}' · ETA actual en el Sheet: {fila[COL_ETA] or '(vacío)'} "
                   f"· ¿Llegó?: {llego_actual or 'sin revisar'}")
        forzar = st.checkbox("Sobrescribir aunque otra persona lo haya cambiado mientras tanto",
                             key=k("forzar"))
        guardar = st.form_submit_button("Guardar cambios", type="primary")

    if not guardar:
        return

    if not bl_nuevo.strip():
        st.error("El BL no puede quedar vacío.")
        return
    eta_texto = eta.isoformat() if eta else eta_crudo    # en blanco = se conserva lo que había
    if salida and eta and salida > eta:
        st.error("La fecha de salida no puede ser posterior al ETA.")
        return
    if clave_bl(bl_nuevo) != clave_bl(bl_original) and clave_bl(bl_nuevo) in _bls_existentes(datos):
        st.error(f"Ya existe otro embarque con el BL '{bl_nuevo.strip()}'.")
        return
    # Se valida aquí además de en sheets_io para dar el mensaje antes de gastar
    # una escritura y para que el usuario lo vea junto al campo que lo causó.
    if confirmado:
        problema = validar_eta_confirmado(eta_texto, fila.get(COL_FECHA_DECLARACION))
        if problema:
            st.error(problema)
            return

    cambios = {
        COL_BL: bl_nuevo.strip(),
        COL_DESC: descripcion.strip(),
        COL_CANT: cantidad.strip(),
        COL_PAIS: pais.strip(),
        COL_VIA: via,
        COL_ETA: eta_texto,
        COL_FECHA_SALIDA: salida.isoformat() if salida else "",
    }
    if con_modelo:
        cambios[COL_MODELO] = modelo.strip()
    if con_oc_ee:
        cambios[COL_OC] = oc.strip()
        cambios[COL_EE] = ee.strip()
    if con_cliente:
        cambios[COL_CLIENTE_STOCK] = cliente.strip()
    if opciones_empresa:
        cambios[COL_EMPRESA_EMBARQUE] = empresa

    ok, mensaje = actualizar_embarque(bl_original, categoria, cambios, fila_sugerida=n_fila,
                                      sello_esperado=sello, forzar=forzar)
    if ok:
        detalles = []
        if eta_crudo != eta_texto:
            detalles.append(f"ETA {eta_crudo or 'vacío'} → {eta_texto}")
        if bl_nuevo.strip() != bl_original:
            detalles.append(f"BL {bl_original} → {bl_nuevo.strip()}")
        registrar_log("Edición", bl_nuevo.strip(), categoria, "; ".join(detalles) or "campos varios")
        aviso_pago = _pagos_sigue_al_bl(datos, bl_original, bl_nuevo.strip())
        invalidar_caches()
        # Seguir en el MISMO embarque. El selector recuerda la opción por su texto
        # («BL · descripción · categoría»); si cambió la descripción o el BL, ese texto
        # ya no existe y Streamlit volvía al primero de la lista, con riesgo de editar
        # otro embarque sin darse cuenta. Se preselecciona por BL + fila del Sheet.
        st.session_state["editar_bl"] = bl_nuevo.strip()
        st.session_state["editar_fila"] = n_fila
        st.session_state.pop("sel_editar", None)
        if aviso_pago:
            avisar_tras_recarga(aviso_pago, "aviso")
        avisar_tras_recarga(f"Embarque {bl_nuevo.strip()} actualizado.")
        st.rerun()
    else:
        st.error(mensaje)


# ---------------------------------------------------------------------------
# CARGA MASIVA
# ---------------------------------------------------------------------------
def _plantilla_excel() -> bytes:
    buffer = io.BytesIO()
    columnas = REQUIRED_COLUMNS + [COL_MODELO, COL_FECHA_SALIDA, COL_CLIENTE_STOCK, COL_VIA,
                                   COL_EMPRESA_EMBARQUE]
    ejemplo = pd.DataFrame(
        [{
            COL_BL: "EGLV142653674620",
            COL_DESC: "Montacargas",
            COL_CANT: "4 unidades",
            COL_PAIS: "China",
            COL_ETA: "2026-08-25",
            COL_MODELO: "ERP3.0MXLG / ERP20UXTL",
            COL_FECHA_SALIDA: "",
            COL_CLIENTE_STOCK: "",
            COL_VIA: VIA_MARITIMA,
            COL_EMPRESA_EMBARQUE: "",
        }],
        columns=columnas,
    )
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        ejemplo.rename(columns=_sio.ENCABEZADO_EN_SHEET).to_excel(writer, index=False, sheet_name="Embarques")
    return buffer.getvalue()


def form_carga_masiva(datos: dict):
    _titulo("Carga Masiva desde Excel")
    st.download_button(
        "Descargar plantilla",
        data=_plantilla_excel,
        on_click="ignore",
        file_name="plantilla_embarques_antillana.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    categoria = st.selectbox("Categoría de destino (todo el archivo se carga aquí)", CATEGORIAS,
                             key="masiva_categoria")
    columnas_opcionales = [COL_FECHA_SALIDA, COL_VIA]
    if categoria in CATEGORIAS_CON_MODELO:
        columnas_opcionales.append(COL_MODELO)
    if categoria in CATEGORIAS_CON_CLIENTE_STOCK:
        columnas_opcionales.append(COL_CLIENTE_STOCK)
    if categoria in CATEGORIAS_CON_OC_EE:
        columnas_opcionales += [COL_OC, COL_EE]
    if categoria in EMPRESAS_POR_CATEGORIA_FILA:
        columnas_opcionales.append(COL_EMPRESA_EMBARQUE)
    via_defecto_caption = VIA_AEREA if categoria == "Aéreos" else VIA_MARITIMA
    st.caption("Columnas obligatorias: " + ", ".join(REQUIRED_COLUMNS) +
               ". Opcionales para esta categoría: " + ", ".join(f"'{_sio.ENCABEZADO_EN_SHEET.get(c, c)}'" for c in columnas_opcionales) +
               f". Si no incluyes '{COL_VIA}', se asume {via_defecto_caption} (según la categoría de destino). "
               "El ETA puede venir en cualquier formato reconocible; se guarda como AAAA-MM-DD.")
    if categoria in EMPRESAS_POR_CATEGORIA_FILA:
        st.caption(f"'{COL_EMPRESA_EMBARQUE}' (opcional) debe ser una de: " +
                   ", ".join(EMPRESAS_POR_CATEGORIA_FILA[categoria]) + ". Vacía = sin asignar.")
    elif categoria in EMPRESA_POR_CATEGORIA:
        st.caption(f"La empresa de esta categoría es {EMPRESA_POR_CATEGORIA[categoria]}: "
                   "no hace falta columna de empresa.")

    archivo = st.file_uploader("Archivo .xlsx", type=["xlsx"], key="masiva_archivo")
    if archivo is None:
        return

    try:
        # fillna(""): una celda vacía de Excel llega como NaN aunque se pida texto.
        # Sin esto, bastaba una celda en blanco (Cantidad, País, Modelo, Cliente,
        # OC, EE) para que Google rechazara la carga ENTERA con 'Out of range
        # float values are not JSON compliant', y un BL vacío contaba como 'nan'.
        nuevo = pd.read_excel(archivo, dtype=str).fillna("")
    except Exception as e:
        st.error(f"No se pudo leer el archivo: {e}")
        return

    mapa = {}
    for canon in REQUIRED_COLUMNS + columnas_opcionales:
        for real in nuevo.columns:
            # Mismo criterio que al leer el Sheet: 'Cliente/Stock' o 'Pais Origen' valen
            # por 'Cliente' y 'Pais_Origen'. Antes una columna opcional escrita
            # así se descartaba sin avisar.
            if real not in mapa and _norm_encabezado(real) == _norm_encabezado(canon):
                mapa[real] = canon
                break
    nuevo = nuevo.rename(columns=mapa)

    faltantes = [c for c in REQUIRED_COLUMNS if c not in nuevo.columns]
    if faltantes:
        st.error(f"Faltan columnas obligatorias: {', '.join(faltantes)}. Usa la plantilla.")
        return

    columnas_a_usar = REQUIRED_COLUMNS + [c for c in columnas_opcionales if c in nuevo.columns]
    nuevo = nuevo[columnas_a_usar].dropna(how="all").copy()
    nuevo = nuevo[nuevo[COL_BL].astype(str).str.strip().ne("") | nuevo[COL_DESC].astype(str).str.strip().ne("")]

    invalidas, normalizadas = [], []
    for i, valor in enumerate(nuevo[COL_ETA]):
        f = parsear_fecha(valor)
        if f is None:
            invalidas.append((i + 2, valor))
            normalizadas.append("")
        else:
            normalizadas.append(f.isoformat())
    if invalidas:
        st.error("Hay fechas ETA que no se pudieron interpretar en las filas: " +
                 ", ".join(f"{fila} ('{val}')" for fila, val in invalidas))
        return
    nuevo[COL_ETA] = normalizadas

    if COL_FECHA_SALIDA in nuevo.columns:
        # Opcional: si viene ilegible se deja en blanco, en vez de bloquear la
        # carga completa por una columna que no es obligatoria.
        nuevo[COL_FECHA_SALIDA] = [
            (parsear_fecha(v).isoformat() if parsear_fecha(v) else "") for v in nuevo[COL_FECHA_SALIDA]
        ]

    if COL_EMPRESA_EMBARQUE in nuevo.columns:
        # Lista cerrada: se normaliza (mayúsculas/acentos) contra las empresas de
        # esta categoría; un nombre que no calza detiene la carga, igual que un
        # ETA ilegible, en vez de guardar "Tecni caribe" como si fuera otra empresa.
        validas_emp = EMPRESAS_POR_CATEGORIA_FILA[categoria]
        empresas_norm, empresas_mal = [], []
        for i, valor in enumerate(nuevo[COL_EMPRESA_EMBARQUE]):
            canon = canonizar_empresa(valor)
            if canon is None or (canon and canon not in validas_emp):
                empresas_mal.append((i + 2, valor))
                empresas_norm.append("")
            else:
                empresas_norm.append(canon)
        if empresas_mal:
            st.error(f"Hay empresas no válidas para '{categoria}' en las filas: " +
                     ", ".join(f"{fila} ('{val}')" for fila, val in empresas_mal) +
                     ". Valores permitidos: " + ", ".join(validas_emp) + ".")
            return
        nuevo[COL_EMPRESA_EMBARQUE] = empresas_norm

    # Texto libre tolerante: cualquier variante reconocible de "aéreo" o de
    # "marítimo" (con/sin acento, mayúsculas, sinónimos) se guarda como tal.
    # Lo que no se reconoce -- celda vacía, texto raro, o si el archivo ni
    # siquiera trae esta columna -- se resuelve según la categoría de destino
    # elegida arriba: si es "Aéreos" se asume Aéreo (igual que ya hace el alta
    # manual), y para el resto de categorías se asume Marítimo.
    #
    # Antes, todo lo que no calzara EXACTAMENTE con una variante de "aéreo"
    # cala a Marítimo sin mirar la categoría -- así, cargar un lote entero en
    # "Aéreos" sin rellenar esta columna en el Excel los dejaba marcados como
    # marítimos, y el resto de la app los mostraba "en puerto" en vez de "en
    # aeropuerto".
    via_defecto = VIA_AEREA if categoria == "Aéreos" else VIA_MARITIMA
    aereo_variantes = ("aereo", "aerea", "avion", "air", "aire")
    maritimo_variantes = ("maritimo", "maritima", "barco", "buque", "sea", "ship", "naval")

    def _via_resuelta(v):
        n = _norm(v)
        if n in aereo_variantes:
            return VIA_AEREA
        if n in maritimo_variantes:
            return VIA_MARITIMA
        return via_defecto

    if COL_VIA in nuevo.columns:
        nuevo[COL_VIA] = [_via_resuelta(v) for v in nuevo[COL_VIA]]
    else:
        nuevo[COL_VIA] = via_defecto

    existentes = _bls_existentes(datos)
    bl_escrito = nuevo[COL_BL].astype(str).str.strip()
    bl_norm = bl_escrito.map(clave_bl)
    dup_archivo = bl_norm.duplicated(keep="first") & bl_norm.ne("")
    if dup_archivo.any():
        st.warning("El archivo trae BL repetidos internamente; solo se cargará la primera aparición de: " +
                   ", ".join(sorted(set(bl_escrito[dup_archivo]))))
    es_dup = bl_norm.isin(existentes) | dup_archivo
    if es_dup.any():
        ya = sorted({b for b in bl_escrito[bl_norm.isin(existentes)] if b})
        if ya:
            st.warning("Estos BL ya existen en el sistema y no se cargarán de nuevo: " + ", ".join(ya))

    nuevos = nuevo[~es_dup]
    if nuevos.empty:
        st.info("No hay embarques nuevos que cargar.")
        return

    st.write(f"Vista previa de {len(nuevos)} embarque(s) que se cargarán en **{categoria}**:")
    st.dataframe(nuevos, width="stretch", hide_index=True)

    if st.button(f"Confirmar carga de {len(nuevos)} embarque(s)", type="primary"):
        ok, mensaje = append_rows_bulk(nuevos, categoria)
        if ok:
            registrar_log("Carga masiva", "", categoria, f"{len(nuevos)} embarque(s)")
            invalidar_caches()
            # Con su categoría: sin ella la empresa de las categorías de empresa fija (Generadores,
            # Elevadores, Agrícola…) quedaba en blanco en Pagos, y en Pagos blanco cuenta como Antillana.
            ok_pago, msg_pago = sincronizar_pagos_con_transito(nuevos.assign(Categoria=categoria), pd.DataFrame())
            if not ok_pago:
                avisar_tras_recarga(f"Los embarques se cargaron, pero no se pudieron reflejar en Pagos "
                                    f"automáticamente ({msg_pago}). Se sincronizarán solos la próxima vez "
                                    "que alguien abra esa pestaña.", "aviso")
            invalidar_caches()   # otra vez: la lectura de fondo pudo pasar antes de crear las filas de Pagos
            avisar_tras_recarga(f"{len(nuevos)} embarque(s) cargado(s) en '{categoria}'.")
            st.rerun()
        else:
            st.error(mensaje)


# ---------------------------------------------------------------------------
# HISTÓRICO
# ---------------------------------------------------------------------------
@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _preparar_historico(historico: pd.DataFrame) -> pd.DataFrame:
    """Histórico crudo -> DataFrame con fecha parseada, año, mes y tiempos de
    ciclo. Nada se borra nunca de la pestaña 'Recibido (Mes)': cada recepción
    queda ahí con su fecha, así que en noviembre se puede consultar julio del año
    pasado igual que el mes en curso.

    La llegada que se lee aquí es la CONGELADA al archivar
    (Fecha_Llegada_Puerto), no el ETA vivo: si alguien mueve un ETA meses
    después, los ciclos ya medidos no cambian."""
    df = historico.copy()
    if df.empty:
        return df
    df["FechaParsed"] = [parsear_fecha(v) for v in df.get("Fecha_Recibido", [])]
    df = df[df["FechaParsed"].notna()].copy()
    if df.empty:
        return df
    df["Anio"] = [f.year for f in df["FechaParsed"]]
    df["Mes"] = [f.month for f in df["FechaParsed"]]
    if COL_PAIS in df.columns:
        df[COL_PAIS] = paises_legibles(df[COL_PAIS])
    if "Categoria_Origen" in df.columns:
        df["Categoria_Origen"] = df["Categoria_Origen"].replace("", "Sin categoría").fillna("Sin categoría")
    else:
        df["Categoria_Origen"] = "Sin categoría"

    salida = _columna_fechas(df, COL_FECHA_SALIDA)
    puerto = _columna_fechas(df, COL_FECHA_LLEGADA_PUERTO)
    declaracion = _columna_fechas(df, COL_FECHA_DECLARACION)
    almacen = _columna_fechas(df, COL_FECHA_ALMACEN)
    df["F_Puerto"], df["F_Declaracion"], df["F_Almacen"] = puerto, declaracion, almacen
    df["CicloPuertoAlmacen"] = [(a - p).days if (a and p and a >= p) else None
                                for p, a in zip(puerto, almacen)]
    df["CicloLlegadaDeclaracion"] = [(d - p).days if (p and d and d >= p) else None
                                     for p, d in zip(puerto, declaracion)]
    df["CicloTotal"] = [(a - s).days if (s and a and a >= s) else None
                        for s, a in zip(salida, almacen)]
    # Columna de búsqueda precalculada (mismo patrón que enriquecer): el
    # buscador del detalle filtra con un contains sobre este texto ya listo.
    def _col(nombre):
        return df[nombre] if nombre in df.columns else [""] * len(df)
    df["Buscar"] = [
        _norm(f"{bl} {desc} {m} {c}")
        for bl, desc, m, c in zip(_col(COL_BL), _col(COL_DESC),
                                  _col(COL_MODELO), _col(COL_CLIENTE_STOCK))
    ]
    return df.sort_values("FechaParsed").reset_index(drop=True)


def _tabla_detalle(df: pd.DataFrame) -> pd.DataFrame:
    """Vista legible del histórico, con la fecha ya formateada en español."""
    if df.empty:
        return pd.DataFrame(columns=["BL", "Descripción", "Modelo/Serie", "Cliente",
                                     "Cantidad", "Origen", "Fecha recibido", "Liquidación",
                                     "Fecha liquidado", "Categoría", "Registrado por"])
    liquidados = tz.fechas_liquidacion(df)
    salida = pd.DataFrame({
        "BL": df.get(COL_BL, ""),
        "Descripción": df.get(COL_DESC, ""),
        "Modelo/Serie": df.get(COL_MODELO, ""),
        "Cliente": df.get(COL_CLIENTE_STOCK, ""),
        "Cantidad": df.get(COL_CANT, ""),
        "Origen": df.get(COL_PAIS, ""),
        "Fecha recibido": [f"{f.day:02d} {MESES_ES_CORTO[f.month]} {f.year}" for f in df["FechaParsed"]],
        "Liquidación": ["Liquidado" if f else "Sin liquidar" for f in liquidados],
        "Fecha liquidado": [f"{f:%d/%m/%Y}" if f else "—" for f in liquidados],
        "Categoría": df.get("Categoria_Origen", ""),
        "Días puerto→almacén": df.get("CicloPuertoAlmacen", ""),
        "Días llegada→declaración": df.get("CicloLlegadaDeclaracion", ""),
        "Días salida→almacén": df.get("CicloTotal", ""),
        "Tipo": df["Tipo_Recepcion"].replace("", "—") if "Tipo_Recepcion" in df.columns else "—",
        "Registrado por": df.get("Registrado_Por", ""),
    })
    return salida.reset_index(drop=True)


def _fechas_paso(fila: dict) -> tuple:
    """(llegada, declaración, almacén) de un recibido, para la ruta de pasos."""
    return (parsear_fecha(fila.get(COL_FECHA_LLEGADA_PUERTO, "")) or parsear_fecha(fila.get(COL_ETA, "")),
            parsear_fecha(fila.get(COL_FECHA_DECLARACION, "")), parsear_fecha(fila.get(COL_FECHA_ALMACEN, "")))


def _accion(llave: str, tipo: str, clave: str):
    """Abre el formulario de la acción (o lo cierra si ya estaba abierto para esa fila)."""
    st.session_state[llave] = None if st.session_state.get(llave) == (tipo, clave) else (tipo, clave)


def _acciones_recibido(fila: dict, clave: str, sfx: str, llave: str, liquidado: bool, datos: dict):
    """Los botones de una fila abierta (solo administrador) y, debajo, el formulario del que se pulsó."""
    with st.container(horizontal=True, horizontal_alignment="center", vertical_alignment="center"):
        for tipo, prefijo, rotulo in (("liq", "hliq", "Quitar liquidación" if liquidado else "Liquidar con cotejo"),
                                      ("ed", "hed", "Editar fechas"), ("rev", "hrev", "Devolver a puerto")):
            st.button(rotulo, key=f"{prefijo}_{clave}{sfx}", on_click=_accion, args=(llave, tipo, clave),
                      type="secondary" if tipo == "liq" and not liquidado else "tertiary")
    accion = st.session_state.get(llave)
    if not accion or accion[1] != clave:
        return
    with st.container(key=f"hfranja_{accion[0]}{sfx}"):
        if accion[0] == "liq":
            _liquidar_con_cotejo(fila, sfx, llave, datos)
        elif accion[0] == "ed":
            _form_fechas_recibido(fila, llave)
        else:
            _revertir_recepcion(fila, sfx, llave)


def _tabla_recibidos(vista: pd.DataFrame, rol: str, sfx: str, encabezado: str, html_de, liquidaciones: pd.Series,
                     datos: dict, vacio: str, descarga: dict | None = None):
    """La tabla del Histórico, por páginas. `html_de(idx, fila, abierta)` arma cada fila. Las acciones van
    dentro de la fila y solo las ve el administrador."""
    llave = f"hist_accion{sfx}"
    n = tb.filas_a_la_vista(f"hist{sfx}", tuple(vista.index))
    visibles = vista.head(n)
    accion, claves = st.session_state.get(llave), set()
    with st.container(key=f"tbl_hist{sfx}", gap=None):
        if vista.empty:
            st.markdown(encabezado + f'<div class="tb-vacio">{esc(vacio)}</div>', unsafe_allow_html=True)
            return
        if rol != "admin":
            st.markdown(encabezado + "".join(html_de(i, f.to_dict(), False) for i, f in visibles.iterrows()), unsafe_allow_html=True)
        else:
            st.markdown(encabezado, unsafe_allow_html=True)
            for i, serie in visibles.iterrows():
                fila = serie.to_dict()
                clave = clave_fila("hist", str(fila.get(COL_BL, "")).strip(), fila.get("FilaSheet", ""))
                claves.add(clave)
                with tb.fila_con_acciones(f"{clave}{sfx}", html_de(i, fila, bool(accion) and accion[1] == clave), horizontal=False):
                    if str(fila.get(COL_BL, "")).strip():
                        _acciones_recibido(fila, clave, sfx, llave, liquidaciones.get(i) is not None, datos)
                    else:
                        st.caption("Sin BL: no se puede gestionar desde aquí.")
            if accion and accion[1] not in claves:   # la fila ya no está a la vista: se olvida la acción
                st.session_state[llave] = None
    tb.pie_de_tabla(f"hist{sfx}", len(vista), n, descarga=descarga)


@st.fragment
def _liquidacion_vista(df: pd.DataFrame, rol: str, datos: dict):
    """Lista «Liquidación» del Histórico: todo lo recibido (cualquier año y tipo), lo que lleva más tiempo
    esperando primero. El administrador liquida o quita la liquidación con el cotejo a la vista y puede
    corregir las fechas, dentro de cada fila."""
    df, datos = _al_dia(df, datos, lambda d: _preparar_historico(d["historico"]))
    liquidaciones = pd.Series(tz.fechas_liquidacion(df), index=df.index, dtype=object)
    liquidado = liquidaciones.notna()
    cargos, aviso = tz.leer_cargos(datos, df[COL_BL])
    hoy = hoy_rd()
    filas = df.to_dict("records")
    cargo_de = lambda f: cargos.get(clave_bl(str(f.get(COL_BL, "")).strip()))   # noqa: E731
    estados = pd.Series([uh.estado_bandeja(*_fechas_paso(f), cargo_de(f), bool(str(f.get("Tipo_Recepcion", "") or "").strip()))
                         for f in filas], index=df.index, dtype=object)
    espera = pd.Series([max((hoy - f["FechaParsed"]).days, 0) for f in filas], index=df.index, dtype=int)
    listo = pd.Series([e[0] == "ok" for e in estados], index=df.index, dtype=bool)
    grupos = {"sin": ~liquidado, "ok": ~liquidado & listo, "falta": ~liquidado & ~listo, "liq": liquidado}
    ver = st.session_state.get("hist_liq_ver", "sin")

    with st.container(key="tbflt_liq", horizontal=True):
        busqueda = st.text_input("Buscar", key="hist_liq_busca", placeholder="BL, descripción, modelo o cliente")
        st.button("Limpiar", key="limpiar_liq", on_click=lambda: st.session_state.update(hist_liq_busca="", hist_liq_ver="sin"))
    promedio = uh.promedio(espera[~liquidado])[0].replace(" d", "")
    pieza = lambda i, t, p, c: dict(id=i, titulo=t, valor=int(grupos[i].sum()), pie=p, color=c, activo=ver == i, base=i == "sin")   # noqa: E731
    tb.contenedores("liq", [
        pieza("sin", "Sin liquidar", "embarques", "rojo"), pieza("ok", "Listos", "para liquidar", "verde"),
        pieza("falta", "Con pendientes", "les falta un paso", "ambar"),
        dict(id="espera", titulo="Espera", valor=promedio, pie="días en promedio", color="indigo", fijo=True),
        pieza("liq", "Liquidados", "embarques", "azul"),
    ], tb.alternar("hist_liq_ver", "sin"))
    if aviso:
        st.caption(aviso)

    vista = df[grupos[ver]]
    if busqueda and busqueda.strip():
        vista = vista[vista["Buscar"].str.contains(_norm(busqueda), regex=False, na=False)]
    # Sin liquidar: lo que lleva más tiempo, primero. Liquidados: lo último liquidado, primero.
    orden = (liquidaciones if ver == "liq" else espera).loc[vista.index]
    vista = vista.loc[orden.sort_values(ascending=False, kind="stable").index]

    def html_de(i, fila, abierta):
        return uh.html_fila_liquidacion(
            fila, empresa_de_embarque(str(fila.get("Categoria_Origen", "")).strip(), fila.get(COL_EMPRESA_EMBARQUE, "")),
            espera[i], liquidaciones[i], estados[i], cargo_de(fila), _fechas_paso(fila), abierta)

    _tabla_recibidos(vista, rol, "_liq", tb.encabezado_tabla(
        "tb-gL", ["BL", "Descripción y empresa", "Categoría", "Esperando", "Ruta", "Qué falta"]), html_de, liquidaciones, datos,
        "No hay embarques con esta selección.")


VISTAS_HISTORICO = {"almacen": ("Almacén", ""), "cif": ("Venta CIF", "_cif"), "cliente": ("Enviado al cliente", "_cliente")}


def _de_la_vista(df: pd.DataFrame, vista: str) -> pd.DataFrame:
    """Los recibidos de una lista del Histórico, según Tipo_Recepcion."""
    tipo = (df["Tipo_Recepcion"].astype(str).str.strip() if "Tipo_Recepcion" in df.columns
            else pd.Series([""] * len(df), index=df.index))
    if vista == "almacen":
        return df[~tipo.isin(["Venta CIF", "Enviado al Cliente"])]
    return df[tipo == ("Venta CIF" if vista == "cif" else "Enviado al Cliente")]


def mostrar_historico(datos: dict, rol: str):
    st.markdown(uh.CSS + tz.CSS, unsafe_allow_html=True)
    st.markdown(encabezado_html("Histórico de Cargas", "transito", hoy_rd().year), unsafe_allow_html=True)

    crudo = datos["historico"]
    df = _preparar_historico(crudo)
    if crudo.empty:
        st.info(
            "Todavía no hay embarques archivados. Cada vez que marques uno como recibido, queda "
            "guardado aquí de forma permanente con la fecha en que llegó, y se puede consultar en "
            "cualquier momento futuro por mes y por año."
        )
        return
    if df.empty:
        st.warning("Hay registros archivados, pero ninguno tiene una fecha de recibido interpretable.")
        return

    descartados = len(crudo) - len(df)
    if descartados:
        st.caption(f"{descartados} registro(s) del archivo no tienen fecha interpretable y no se están contando.")

    # Tipo de recepción (columna Tipo_Recepcion): lo normal entra a almacén; «Venta CIF» y
    # «Enviado al Cliente» no, así que no se mezclan con los ciclos ni con el conteo de almacén.
    # v5.59: selector con el estilo de las categorías de Tránsito en vez de st.tabs (con tabs se
    # ejecutaban las cuatro vistas en cada recarga). Las claves de la vista de almacén son las de siempre.
    sin_liquidar = sum(1 for f in tz.fechas_liquidacion(df) if f is None)

    rotulos = {k: f"{nombre} · {len(_de_la_vista(df, k))}" for k, (nombre, _) in VISTAS_HISTORICO.items()} \
        | {"liq": f"Liquidación · {sin_liquidar}"}
    with st.container(key="tbseg_corta_hist"):
        elegido = selector_horizontal("Tipo de recepción", list(rotulos), key="hist_flujo", formato=rotulos.get, ancho="content")
    if elegido == "liq":
        _liquidacion_vista(df, rol, datos)
        return
    nombre, sfx = VISTAS_HISTORICO[elegido]
    df_t = _de_la_vista(df, elegido)
    if df_t.empty:
        st.info(f"No hay embarques archivados como «{nombre}».")
        return
    _historico_vista(df_t, rol, sfx, sfx, datos)


def _opciones_periodo(df: pd.DataFrame) -> list:
    """Meses con datos (más reciente primero) y, después, cada año completo."""
    meses = sorted({(int(a), int(m)) for a, m in zip(df["Anio"], df["Mes"])}, reverse=True)
    anios = sorted({a for a, _ in meses}, reverse=True)
    return [("mes", a, m) for a, m in meses] + [("anio", a, 0) for a in anios]


def _rotulo_periodo(p) -> str:
    return f"{MESES_ES[p[2]]} {p[1]}" if p[0] == "mes" else f"Todo {p[1]}"


def _meses_de_la_curva(df: pd.DataFrame, anio: int, hoy: date) -> list:
    """[(año, mes)] de la curva: los doce meses que terminan hoy si es el año en curso (así enero no sale con
    un solo punto), o el año completo si es uno pasado. Sin meses vacíos antes del primer recibido."""
    fin = hoy.year * 12 + hoy.month - 1 if anio == hoy.year else anio * 12 + 11
    primero = min(int(a) * 12 + int(m) - 1 for a, m in zip(df["Anio"], df["Mes"]))
    return [(k // 12, k % 12 + 1) for k in range(min(max(fin - 11, primero), fin - 1), fin + 1)]


def _limpiar_historico(sfx: str, inicial):
    st.session_state[f"hist_busca{sfx}"] = ""
    st.session_state[f"hist_periodo{sfx}"] = inicial
    st.session_state.pop(f"hist_ver{sfx}", None)
    limpiar_filtro(f"hist_pais{sfx}")


@st.fragment   # v5.47: filtrar no recalcula la app entera
def _historico_vista(df: pd.DataFrame, rol: str, sfx: str, arch: str, datos: dict):
    """Lo recibido en el periodo: contenedores, la curva por mes (tocar un mes lo elige) y la tabla."""
    lista = next(k for k, (_, s) in VISTAS_HISTORICO.items() if s == sfx)
    al_dia = _al_dia(df, datos, lambda d: _de_la_vista(_preparar_historico(d["historico"]), lista))
    df, datos = al_dia if len(al_dia[0]) else (df, datos)   # si la lista quedó vacía, lo dice la próxima corrida completa
    hoy = hoy_rd()
    es_almacen = sfx == ""
    clave_periodo, clave_curva = f"hist_periodo{sfx}", f"hist{sfx or '_alm'}"
    periodos = _opciones_periodo(df)
    inicial = ("mes", hoy.year, hoy.month) if ("mes", hoy.year, hoy.month) in periodos else periodos[0]
    if st.session_state.get(clave_periodo) not in periodos:
        st.session_state[clave_periodo] = inicial
    periodo = st.session_state[clave_periodo]
    paises = ["Todos"] + sorted({str(p).strip() for p in df.get(COL_PAIS, []) if str(p).strip()})
    pais = valor_previo(f"hist_pais{sfx}", paises, "Todos")
    buscado = _norm(str(st.session_state.get(f"hist_busca{sfx}", "") or ""))

    def _del_periodo(d):
        d = d[d["Anio"] == periodo[1]]
        return d[d["Mes"] == periodo[2]] if periodo[0] == "mes" else d

    base = df[df["Buscar"].str.contains(buscado, regex=False, na=False)] if buscado else df
    with st.container(key=f"tbflt_hist{sfx}", horizontal=True):
        st.text_input("Buscar", key=f"hist_busca{sfx}", placeholder="BL, descripción, modelo o cliente")
        st.selectbox("Periodo", periodos, format_func=_rotulo_periodo, key=clave_periodo)
        selectbox_sincronizado("País", paises, f"hist_pais{sfx}", str, pais)
        st.button("Limpiar", key=f"limpiar_hist{sfx}", on_click=_limpiar_historico, args=(sfx, inicial))
        tb.pie_filtros({f"hist_busca{sfx}": "", clave_periodo: inicial, st.session_state[f"hist_pais{sfx}_wk"]: "Todos"})
    if pais != "Todos":
        base = base[base[COL_PAIS].astype(str).str.strip() == pais]
    filtrado = _del_periodo(base)
    liquidaciones = pd.Series(tz.fechas_liquidacion(filtrado), index=filtrado.index, dtype=object)
    liquidado = liquidaciones.notna()

    # -------------------- CONTENEDORES --------------------
    etiqueta = _rotulo_periodo(periodo)
    ver = st.session_state.get(f"hist_ver{sfx}", "todos")
    dias = lambda c: uh.promedio(filtrado[c])[0].replace(" d", "")   # noqa: E731
    tb.contenedores(f"hist{sfx}", [
        dict(id="todos", titulo="Recibidos", valor=len(filtrado), color="teal", activo=ver == "todos", base=True,
             pie=f"en {MESES_ES[periodo[2]].lower()}" if periodo[0] == "mes" else f"en {periodo[1]}"),
        dict(id="sin", titulo="Sin liquidar", valor=int((~liquidado).sum()), pie="embarques", color="rojo", activo=ver == "sin"),
        dict(id="liq", titulo="Liquidados", valor=int(liquidado.sum()), pie="embarques", color="verde", activo=ver == "liq"),
        dict(id="alm", titulo="Puerto a almacén", valor=dias("CicloPuertoAlmacen") if es_almacen else "—",
             pie="días en promedio", color="indigo", fijo=True),
        dict(id="dec", titulo="Llegada a declaración", valor=dias("CicloLlegadaDeclaracion"), pie="días en promedio",
             color="pizarra", fijo=True),
    ], tb.alternar(f"hist_ver{sfx}", "todos"))

    # -------------------- RECIBIDOS POR MES --------------------
    meses = _meses_de_la_curva(df, periodo[1], hoy)
    por_mes = base.groupby(["Anio", "Mes"]).size().to_dict()
    conteo = [int(por_mes.get(m, 0)) for m in meses]
    elegido = meses.index(periodo[1:]) if periodo[0] == "mes" and periodo[1:] in meses else None
    if sum(conteo):
        n = len(filtrado)
        por_pais = filtrado[COL_PAIS].astype(str).str.strip().replace("", NO_ESPECIFICADO).value_counts()
        detalle = (f"{etiqueta}: {n} embarque{'' if n == 1 else 's'}"
                   + "".join(f", {c} de {p}" for p, c in list(por_pais.items())[:3])
                   + f". Promedio: {sum(conteo) / len(conteo):.1f} al mes")
        puntos = [{"n": c, "eje": MESES_ES_CORTO[m], "sub": a if i == 0 or m == 1 else ""}
                  for i, ((a, m), c) in enumerate(zip(meses, conteo))]

        def _tocar_mes():
            i = st.session_state.get(f"tbtoque_{clave_curva}")
            nuevo = ("mes", *meses[i]) if i is not None else ("anio", periodo[1], 0)
            if nuevo in periodos:   # un mes sin recibidos no es un periodo: tocarlo no cambia nada
                st.session_state[clave_periodo] = nuevo

        st.session_state[f"tbtoque_{clave_curva}"] = elegido   # la curva sigue al filtro Periodo
        tb.curva(clave_curva, tb.titulo("Recibidos por mes", detalle),
                 tb.html_curva(clave_curva, puntos, [(0, len(meses), tb.AZUL, tb.TURQUESA)], elegido,
                               promedio=sum(conteo) / len(conteo)),
                 list(range(len(meses))),
                 lambda i: f"{MESES_ES[meses[i][1]]} {meses[i][0]}: {conteo[i]} recibidos", _tocar_mes)

    # -------------------- TABLA --------------------
    vista = filtrado[~liquidado] if ver == "sin" else filtrado[liquidado] if ver == "liq" else filtrado
    vista = vista.iloc[::-1]   # lo más reciente primero
    cargos, aviso = tz.leer_cargos(datos, vista[COL_BL]) if len(vista) else ({}, "")
    if aviso:
        st.caption(aviso)
    columna_dias = "CicloPuertoAlmacen" if es_almacen else "CicloLlegadaDeclaracion"

    def html_de(i, fila, abierta):
        return uh.html_fila_recibido(
            fila, empresa_de_embarque(str(fila.get("Categoria_Origen", "")).strip(), fila.get(COL_EMPRESA_EMBARQUE, "")),
            fila.get("FechaParsed"), liquidaciones.get(i), fila.get(columna_dias),
            cargos.get(clave_bl(str(fila.get(COL_BL, "")).strip())), _fechas_paso(fila), abierta)

    _tabla_recibidos(vista, rol, sfx, tb.encabezado_tabla(
        "tb-gH", ["Empresa", "BL", "Descripción", "Origen", "Recibido",
                  "Puerto a almacén" if es_almacen else "Llegada a declaración", "Estado"]), html_de, liquidaciones, datos,
        "Ningún embarque coincide con lo que buscas." if buscado or pais != "Todos" else "No hay embarques con esta selección.",
        dict(label="Descargar Excel", data=lambda: _df_a_excel(_tabla_detalle(vista.iloc[::-1]), etiqueta),
             file_name=f"recibidos{arch}_{periodo[1]}{f'_{periodo[2]:02d}' if periodo[0] == 'mes' else ''}.xlsx",
             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"dl_mes{sfx}"))
    _resumen_anual(df, sfx, arch)


def _fecha_o_none(v):
    return v if isinstance(v, date) and not pd.isna(v) else None


def _liquidar_con_cotejo(fila: dict, sfx: str, llave: str, datos: dict):
    """v5.60: liquidar desde el Histórico con el cotejo a la vista (llegada, declaración, impuestos,
    adicionales y almacén). La liquidación sigue siendo un cotejo MANUAL (DECISIONS #51): si algo
    figura pendiente, el administrador puede liquidar igual, pero debe confirmarlo y queda en el log."""
    bl = str(fila.get(COL_BL, "")).strip()
    categoria = str(fila.get("Categoria_Origen", "")).strip()
    fecha_liq, ilegible = tz.liquidacion_de(fila)
    cargos, aviso = tz.leer_cargos(datos, [bl])
    cargo = cargos.get(clave_bl(bl))
    faltan = tz.pendientes_de(cargo)
    llegada = parsear_fecha(fila.get(COL_FECHA_LLEGADA_PUERTO, "")) or parsear_fecha(fila.get(COL_ETA, ""))
    declaracion = parsear_fecha(fila.get(COL_FECHA_DECLARACION, ""))
    almacen = parsear_fecha(fila.get(COL_FECHA_ALMACEN, ""))
    sello = str(fila.get(COL_ACTUALIZACION, "") or "").strip()

    st.markdown(f"**{'Liquidación' if fecha_liq else 'Liquidar'} {esc(bl)} con cotejo**")
    st.markdown(uh.html_cotejo(llegada, declaracion, almacen, cargo, fila.get("Tipo_Recepcion", "")),
                unsafe_allow_html=True)
    if aviso:
        st.caption(aviso)

    def _guardar(nueva, detalle):
        ok, mensaje = tz.fijar_liquidacion(bl, RECIBIDO_SHEET, nueva, fila_sugerida=fila.get("FilaSheet"),
                                           sello_esperado=sello)
        if not ok:
            st.error(mensaje)
            return
        registrar_log("Liquidado" if nueva else "Liquidación quitada", bl, categoria, detalle)
        st.session_state[llave] = None
        invalidar_caches()
        avisar_tras_recarga(f"BL {bl}: liquidado el {nueva:%d/%m/%Y}." if nueva else f"BL {bl}: quedó sin liquidar.")
        st.rerun()

    cancelar = lambda: st.session_state.update({llave: None})   # noqa: E731
    clave = f"{bl}_{fila.get('FilaSheet', '')}{sfx}"
    if fecha_liq:
        st.caption(f"Liquidado el {fecha_liq:%d/%m/%Y}. Quítalo solo si se marcó por error.")
        c1, c2, _ = st.columns([1, 1.4, 3])
        c1.button("Cerrar", key=f"liq_cerrar_{clave}", width="stretch", on_click=cancelar)
        if c2.button("Quitar liquidado", key=f"liq_quitar_{clave}", width="stretch"):
            _guardar(None, f"estaba {fecha_liq.isoformat()}")
        return
    if ilegible:
        st.warning(f"La celda Fecha_Liquidado dice «{ilegible}», que no es una fecha. Al liquidar aquí se reemplaza.")
    confirmado = True
    if faltan:
        st.warning("Todavía figura pendiente: " + ", ".join(faltan) + ".")
        confirmado = st.checkbox("Cotejé y liquido aunque figure pendiente", key=f"liq_conf_{clave}")
    c0, c1, c2, _ = st.columns([1.3, 1, 1.4, 2], vertical_alignment="bottom")
    nueva = c0.date_input("Fecha de liquidación", value=hoy_rd(), format="DD/MM/YYYY", key=f"liq_fecha_{clave}")
    c1.button("Cancelar", key=f"liq_cancelar_{clave}", width="stretch", on_click=cancelar)
    if c2.button("Liquidar", key=f"liq_ok_{clave}", type="primary", width="stretch", disabled=not confirmado):
        _guardar(nueva, "cotejo completo" if not faltan else "con pendientes: " + ", ".join(faltan))


def _revertir_recepcion(fila: dict, sfx: str, llave: str):
    bl = str(fila.get(COL_BL, "")).strip()
    guardada = str(fila.get("Categoria_Origen", "")).strip()
    if guardada in CATEGORIAS:
        categoria = guardada
        st.markdown(f"**¿Revertir la recepción de {esc(bl)}?** Sale del Histórico y vuelve a **{esc(categoria)}** "
                    "en Puerto/Aeropuerto, con su llegada y su declaración intactas.")
    else:
        st.markdown(f"**¿Revertir la recepción de {esc(bl)}?** Se archivó sin categoría de origen: elige a dónde devolverlo.")
        categoria = st.selectbox("Categoría de destino", CATEGORIAS, key=f"cat_revertir{sfx}")

    c1, c2, _ = st.columns([1, 1.4, 3])
    c1.button("Cancelar", key=f"btn_rev_cancelar{sfx}", width="stretch",
              on_click=lambda: st.session_state.update({llave: None}))
    if c2.button("Revertir recepción", key=f"btn_revertir{sfx}", type="primary", width="stretch"):
        ok, mensaje = quitar_de_recibido(bl, categoria_manual=categoria, fila_sugerida=fila.get("FilaSheet"),
                                         sello_esperado=str(fila.get(COL_ACTUALIZACION, "") or "").strip())
        if ok:
            registrar_log("Reversa de recibido", bl, categoria)
            st.session_state[llave] = None
            invalidar_caches()
            avisar_tras_recarga(f"El BL {bl} volvió a '{categoria}'.")
            st.rerun()
        else:
            st.error(mensaje)


def _form_fechas_recibido(fila_f: dict, llave: str):
    bl_f = str(fila_f[COL_BL]).strip()
    sufijo = f"{bl_f}_{fila_f.get('FilaSheet', '')}"
    f_puerto, f_decl, f_alm = (_fecha_o_none(fila_f.get(k)) for k in ("F_Puerto", "F_Declaracion", "F_Almacen"))
    es_cif_f = str(fila_f.get("Tipo_Recepcion", "") or "").strip() in ("Venta CIF", "Enviado al Cliente")
    st.markdown(tb.titulo(f"Fecha de recibido de {bl_f}"), unsafe_allow_html=True)
    st.caption("Si la cambias a otro mes, el embarque pasa a ese mes en el histórico."
               + (" En Venta CIF y Enviado al cliente, la fecha de recibido es la de la declaración." if es_cif_f else ""))
    with st.form(f"form_fechas_recibido_{sufijo}"):
        c1, c2, c3 = st.columns(3)
        if es_cif_f:
            nuevo_alm = None
            nueva_decl = c1.date_input("Fecha de recibido (declaración)", value=f_decl,
                                       format="DD/MM/YYYY", key=f"fr_decl_{sufijo}")
        else:
            nuevo_alm = c1.date_input("Fecha de recibido en almacén", value=f_alm,
                                      format="DD/MM/YYYY", key=f"fr_alm_{sufijo}")
            nueva_decl = c3.date_input("Fecha de declaración", value=f_decl,
                                       format="DD/MM/YYYY", key=f"fr_decl_{sufijo}")
        nueva_llegada = c2.date_input("Llegada a puerto", value=f_puerto,
                                      format="DD/MM/YYYY", key=f"fr_llegada_{sufijo}")
        g1, g2, _ = st.columns([1, 1.4, 3])
        cancelar = g1.form_submit_button("Cancelar", width="stretch")
        guardar_f = g2.form_submit_button("Guardar fecha", type="primary", width="stretch")
    if cancelar:
        st.session_state[llave] = None
        st.rerun()
    if guardar_f:
        def _cambio(nueva, vieja):
            return nueva if (nueva and nueva != vieja) else None
        c_llegada = _cambio(nueva_llegada, f_puerto)
        c_decl = _cambio(nueva_decl, f_decl)
        c_alm = _cambio(nuevo_alm, f_alm)
        ok, mensaje = corregir_fechas_recibido(
            bl_f, fila_sugerida=fila_f.get("FilaSheet"), llegada=c_llegada,
            declaracion=c_decl, almacen=c_alm,
            sello_esperado=str(fila_f.get(COL_ACTUALIZACION, "") or "").strip())
        if ok and not mensaje:
            detalle = "; ".join(f"{n} {f.isoformat()}" for n, f in
                                (("llegada", c_llegada), ("declaración", c_decl), ("almacén", c_alm)) if f)
            registrar_log("Fechas de recibido corregidas", bl_f, str(fila_f.get("Categoria_Origen", "")), detalle)
            st.session_state[llave] = None
            invalidar_caches()
            avisar_tras_recarga(f"Fechas corregidas para el BL {bl_f}: {detalle}.")
            st.rerun()
        elif ok:
            st.info(mensaje)
        else:
            st.error(mensaje)


def _resumen_anual(df: pd.DataFrame, sfx: str, arch: str):
    """Resumen por mes y categoría y las descargas completas, cerrado al pie (el gráfico del año
    va arriba desde v5.59)."""
    hoy = hoy_rd()
    with st.container(key=f"tbmas_hist{sfx}"), st.expander("Resumen anual y descargas"):
        anios = sorted(df["Anio"].unique(), reverse=True)
        idx_anio = anios.index(hoy.year) if hoy.year in anios else 0
        anio_sel = int(st.selectbox("Año", anios, index=idx_anio, key=f"hist_anio{sfx}"))
        df_anio = df[df["Anio"] == anio_sel]
        resumen = pd.crosstab(df_anio["Mes"], df_anio["Categoria_Origen"])
        resumen = resumen.reindex(range(1, 13), fill_value=0)
        resumen.insert(len(resumen.columns), "Total", resumen.sum(axis=1))
        resumen.index = [MESES_ES[m] for m in range(1, 13)]
        resumen.index.name = "Mes"
        fila_total = pd.DataFrame([resumen.sum(axis=0)], index=[f"Total {anio_sel}"])
        tabla_resumen = pd.concat([resumen, fila_total])
        st.markdown(f'<p style="text-align:center;font-weight:700">Resumen {anio_sel} por mes y categoría</p>', unsafe_allow_html=True)
        centrado = {c: st.column_config.Column(alignment="center") for c in ["_index", *tabla_resumen.columns]}
        st.dataframe(tabla_resumen, width="stretch", column_config=centrado)
        d1, d2 = st.columns(2)
        d1.download_button(
            f"Descargar resumen {anio_sel}",
            data=lambda: _df_a_excel(tabla_resumen.reset_index().rename(columns={"index": "Mes"}), f"Resumen {anio_sel}"),
            on_click="ignore",
            file_name=f"resumen_recibidos{arch}_{anio_sel}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"dl_resumen_anio{sfx}", width="stretch",
        )
        d2.download_button(
            "Descargar histórico completo",
            data=lambda: _df_a_excel(_tabla_detalle(df), "Historico"),
            on_click="ignore",
            file_name=f"historico_recibidos{arch}_completo.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"dl_historico_total{sfx}", width="stretch",
        )


# ---------------------------------------------------------------------------
# HERRAMIENTAS DE ADMINISTRACIÓN
# ---------------------------------------------------------------------------
def _herramienta_fechas(df: pd.DataFrame):
    st.markdown(tb.titulo("Normalizar fechas de ETA"), unsafe_allow_html=True)
    st.caption(
        "Google Sheets interpreta las fechas según el locale del archivo, así que una celda escrita "
        "como 06/08/2026 puede quedar guardada como 6 de agosto o como 8 de junio, y quien la lea "
        "después no tiene forma de saber cuál era. Guardar el ETA como texto AAAA-MM-DD elimina el "
        "problema de raíz — y aquí importa el doble, porque en los embarques confirmados el ETA ES "
        "la fecha de llegada a puerto."
    )
    pendientes, sin_eta = [], []
    for _, r in df.iterrows():
        diag = analizar_eta(r[COL_ETA])
        if diag["tipo"] == "iso":
            continue
        if diag["tipo"] == "vacia":   # no hay nada que convertir: antes la herramienta salía en blanco, sin decir nada (v7.3)
            sin_eta.append(f"{str(r[COL_BL]).strip() or '(sin BL)'} ({r['Categoria']} fila {int(r['FilaSheet'])})")
            continue
        pendientes.append({
            "categoria": r["Categoria"], "fila": int(r["FilaSheet"]),
            "bl": str(r[COL_BL]).strip() or "(sin BL)",
            "descripcion": str(r[COL_DESC])[:40], **diag,
        })

    if sin_eta:
        st.info(f"{len(sin_eta)} embarque(s) no tienen ETA; complétalo en «Editar» o en el Sheet: " + ", ".join(sin_eta))
    if not pendientes:
        st.success("Todos los ETA escritos ya están en formato AAAA-MM-DD. No hay nada que normalizar." if sin_eta else
                   "Todos los ETA ya están en formato AAAA-MM-DD. No hay nada que normalizar.")
        return

    ambiguas = [p for p in pendientes if p["tipo"] == "ambigua"]
    convertibles = [p for p in pendientes if p["tipo"] == "convertible"]
    ilegibles = [p for p in pendientes if p["tipo"] == "ilegible"]

    if ilegibles:
        st.error(
            f"{len(ilegibles)} ETA no se pueden interpretar de ninguna forma y hay que corregirlos a mano "
            "en el Sheet: " + ", ".join(f"{p['bl']} (fila {p['fila']} de {p['categoria']}: '{p['crudo']}')"
                                        for p in ilegibles)
        )

    criterio = "Día/Mes/Año (convención dominicana)"
    if ambiguas:
        st.warning(
            f"{len(ambiguas)} fecha(s) admiten dos lecturas porque el día y el mes son ambos ≤ 12. "
            "Elige cómo se escribieron originalmente:"
        )
        criterio = st.radio(
            "Estas fechas se escribieron como:",
            ["Día/Mes/Año (convención dominicana)", "Mes/Día/Año (convención estadounidense)"],
            key="criterio_fechas",
        )
        usar_dm = criterio.startswith("Día")
        st.dataframe(
            pd.DataFrame([{
                "BL": p["bl"], "Categoría": p["categoria"], "Fila": p["fila"],
                "Valor actual": p["crudo"],
                "Se guardará como": (p["dm"] if usar_dm else p["md"]).isoformat(),
                "Otra lectura posible": (p["md"] if usar_dm else p["dm"]).isoformat(),
            } for p in ambiguas]),
            width="stretch", hide_index=True,
        )
    else:
        usar_dm = True

    if convertibles:
        st.info(f"{len(convertibles)} fecha(s) se entienden sin ambigüedad y se convertirán directamente.")
        st.dataframe(
            pd.DataFrame([{
                "BL": p["bl"], "Categoría": p["categoria"], "Fila": p["fila"],
                "Valor actual": p["crudo"], "Se guardará como": p["dm"].isoformat(),
            } for p in convertibles]),
            width="stretch", hide_index=True,
        )

    cambios = [(p["categoria"], p["fila"], p["crudo"], (p["dm"] if usar_dm else p["md"]).isoformat())
               for p in ambiguas]
    cambios += [(p["categoria"], p["fila"], p["crudo"], p["dm"].isoformat()) for p in convertibles]

    if cambios and st.button(f"Convertir {len(cambios)} fecha(s) a AAAA-MM-DD", type="primary"):
        ok, mensaje = normalizar_etas(cambios)
        if ok:
            registrar_log("Normalización de fechas", "", "", f"{len(cambios)} celda(s); criterio={criterio}")
            invalidar_caches()
            # Si alguna celda se saltó (el Sheet cambió), el mensaje lo dice: tiene que leerse.
            avisar_tras_recarga(mensaje, "aviso" if "saltaron" in mensaje else "ok")
            st.rerun()
        else:
            st.error(mensaje)


def _herramienta_salud(df: pd.DataFrame, historico: pd.DataFrame):
    """Lo que el tablero no muestra pero envenena los números: BLs repetidos,
    campos vacíos, fechas imposibles. Vale más media hora limpiando esto que
    cualquier gráfico nuevo."""
    st.markdown(tb.titulo("Salud de los datos"), unsafe_allow_html=True)
    problemas = []

    bls = df[df[COL_BL].astype(str).str.strip() != ""][COL_BL].astype(str).str.strip()
    repetidos = sorted(set(bls[bls.duplicated(keep=False)]))
    if repetidos:
        problemas.append(
            (f"{len(repetidos)} BL repetido(s) entre embarques activos",
             ", ".join(repetidos[:12]) + ("…" if len(repetidos) > 12 else ""),
             "Si son embarques parciales del mismo BL está bien, pero conviene diferenciarlos "
             "(sufijo -1, -2) para que nadie los confunda al editar.")
        )

    sin_fecha = df[df["EstadoTexto"] == EST_SIN_FECHA]
    escrito = sin_fecha[COL_ETA].fillna("").astype(str).str.strip() != ""
    for grupo, que, nota in ((sin_fecha[escrito], "con ETA ilegible", "Arriba tienes el normalizador."),
                             (sin_fecha[~escrito], "sin ETA", "Complétalo en «Editar» o en el Sheet.")):
        if not grupo.empty:
            problemas.append((f"{len(grupo)} embarque(s) {que}",
                              ", ".join(f"{r[COL_BL] or '(sin BL)'} ({r['Categoria']} fila {r['FilaSheet']})"
                                        for _, r in grupo.head(10).iterrows()),
                              f"Quedan fuera de todos los conteos por fecha. {nota}"))

    # Un embarque confirmado con ETA futuro es una contradicción: dice que llegó
    # en una fecha que aún no ocurre, y los días en puerto salen negativos.
    confirmados_futuros = []
    for _, r in df.iterrows():
        if es_llego_si(r.get(COL_LLEGO, "")):
            problema = validar_eta_confirmado(r[COL_ETA], r.get("F_Declaracion"))
            if problema:
                confirmados_futuros.append(f"{r[COL_BL] or '(sin BL)'} ({r['Categoria']} fila {r['FilaSheet']})")
    if confirmados_futuros:
        problemas.append((f"{len(confirmados_futuros)} embarque(s) confirmados con un ETA imposible",
                          ", ".join(confirmados_futuros[:12]),
                          "El ETA quedó en el futuro o después de la declaración. Como en los "
                          "confirmados el ETA ES la fecha de llegada, los contadores de esos "
                          "embarques no son confiables hasta corregirlo."))

    for columna, nombre in ((COL_PAIS, "país de origen"), (COL_DESC, "descripción"),
                            (COL_CANT, "cantidad")):
        vacios = df[df[columna].astype(str).str.strip().isin(["", NO_ESPECIFICADO])]
        if len(vacios):
            problemas.append((f"{len(vacios)} embarque(s) sin {nombre}",
                              ", ".join(str(b) for b in vacios[COL_BL].head(10)),
                              "Campo vacío en el Sheet."))

    # OC y EE son la referencia con la que Compras y Finanzas rastrean la carga
    # suelta y la de la pestaña General. Sin ellas, el embarque aparece en el
    # tablero pero nadie lo puede amarrar a una orden: es el vacío más caro de
    # los que salen aquí.
    con_oc_ee = df[df["Categoria"].isin(CATEGORIAS_CON_OC_EE)]
    if not con_oc_ee.empty:
        def _vacio(valor):
            texto = str(valor or "").strip().upper()
            return texto in ("", "N/A", "NA", "NAN", "NONE", "-", "—")
        sin_ref = con_oc_ee[[_vacio(o) and _vacio(e)
                             for o, e in zip(con_oc_ee.get(COL_OC, ""), con_oc_ee.get(COL_EE, ""))]]
        if not sin_ref.empty:
            por_cat = sin_ref["Categoria"].value_counts().to_dict()
            problemas.append(
                (f"{len(sin_ref)} embarque(s) de Carga Suelta/General/Aéreos sin OC ni EE",
                 ", ".join(f"{r[COL_BL] or '(sin BL)'} ({r['Categoria']} fila {r['FilaSheet']})"
                           for _, r in sin_ref.head(12).iterrows())
                 + " · Total por categoría: "
                 + ", ".join(f"{c}: {n}" for c, n in por_cat.items()),
                 "La app sí lee esas columnas: están vacías en el Sheet. Complétalas desde "
                 "'Editar' o vuelve a importar el lote incluyendo ambas columnas.")
            )

    salida_mala = df[[bool(s and e and s > e) for s, e in zip(df["F_Salida"], df["ETAFecha"])]]
    if not salida_mala.empty:
        problemas.append((f"{len(salida_mala)} embarque(s) con fecha de salida posterior al ETA",
                          ", ".join(str(b) for b in salida_mala[COL_BL].head(10)),
                          "Una de las dos fechas está mal escrita."))

    inconsistentes = []
    for _, r in df.iterrows():
        problema = _validar_orden_flujo(r.get("F_Puerto"), r.get("F_Declaracion"))
        if problema:
            inconsistentes.append(f"{r[COL_BL]} ({r['Categoria']} fila {r['FilaSheet']})")
    if inconsistentes:
        problemas.append((f"{len(inconsistentes)} embarque(s) con fechas del flujo fuera de orden",
                          ", ".join(inconsistentes[:10]),
                          "Ej.: declaración anterior a la llegada. Corrígelo desde 'Corregir fecha' "
                          "en el panel de proceso."))

    if not historico.empty:
        faltos = 0
        for _, r in historico.iterrows():
            if not str(r.get(COL_FECHA_LLEGADA_PUERTO, "")).strip():
                faltos += 1
        if faltos:
            problemas.append((f"{faltos} embarque(s) archivados sin fecha de llegada a puerto",
                              "Registros anteriores al flujo de etapas, o archivados saltándolo.",
                              "No se pueden usar para medir tiempos de ciclo. No hay que corregirlos "
                              "hacia atrás: a partir de ahora entran completos."))

    if not problemas:
        st.success("No se detectaron problemas en los datos cargados.")
        return
    for titulo, detalle, nota in problemas:
        with st.expander(titulo):
            st.write(detalle)
            st.caption(nota)


def respaldo_completo() -> tuple:
    """Copia cruda de TODAS las pestañas del Sheet en un solo .xlsx: valores tal
    cual están, sin enriquecer, sin filtrar y sin reordenar columnas — para que
    sirva para restaurar, no solo para analizar.

    Se lee en vivo, sin la caché de la app, a propósito: un respaldo tiene
    que reflejar el Sheet de este momento, no lo que la pantalla tenía cargado
    hace cinco minutos. Es una sola llamada por lote para TODAS las pestañas,
    y aun así va detrás de un botón y no en cada rerun."""
    try:
        hojas = _con_reintento(lambda: get_spreadsheet().worksheets())
    except Exception as e:  # noqa: BLE001
        return None, f"No se pudo leer el Google Sheet: {e}", 0
    try:
        # La pestaña COMPLETA (solo el nombre, sin rango): antes A1:AZ20000, y una pestaña más larga
        # (la bitácora, con los años) salía cortada en el respaldo sin avisar (v5.42).
        respuesta = _con_reintento(lambda: get_spreadsheet().values_batch_get(
            ["'" + h.title.replace("'", "''") + "'" for h in hojas]))
    except Exception as e:  # noqa: BLE001
        return None, f"Falló la lectura del Google Sheet: {e}", 0
    bloques = respuesta.get("valueRanges", [])
    buffer = io.BytesIO()
    filas_totales = 0
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for hoja, bloque in zip(hojas, bloques):
            valores = bloque.get("values", [])
            # Sin header: la fila 1 se guarda como una fila más, así el respaldo
            # es idéntico al original aunque alguien haya cambiado un encabezado.
            marco = pd.DataFrame(valores) if valores else pd.DataFrame()
            filas_totales += max(len(valores) - 1, 0)
            nombre = "".join(c for c in hoja.title if c.isalnum() or c in " _-")[:31] or "Hoja"
            marco.to_excel(writer, sheet_name=nombre, index=False, header=False)
    return buffer.getvalue(), "", filas_totales


def _herramienta_respaldo():
    st.markdown(tb.titulo("Respaldo"), unsafe_allow_html=True)
    st.caption("Copia cruda de todas las pestañas, tal como están en este momento. "
               "Guárdala fuera de Google Drive: un respaldo dentro de la misma cuenta "
               "no protege contra perder la cuenta.")
    if st.button("Generar respaldo del Sheet completo"):
        with st.spinner("Leyendo todas las pestañas…"):
            contenido, error, filas = respaldo_completo()
        if error:
            st.error(error)
        else:
            st.session_state["respaldo_bytes"] = contenido
            st.session_state["respaldo_nombre"] = (
                f"Respaldo_Embarques_{ahora_rd().strftime('%Y-%m-%d_%H%M')}.xlsx")
            st.session_state["respaldo_filas"] = filas
    if st.session_state.get("respaldo_bytes"):
        st.download_button(
            f"Descargar {st.session_state['respaldo_nombre']} "
            f"({st.session_state.get('respaldo_filas', 0)} filas)",
            data=st.session_state["respaldo_bytes"],
            file_name=st.session_state["respaldo_nombre"],
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


# --- Bitácora: archivo anual (v5.42) -----------------------------------------
# La pestaña 'Log' crece sin tope y la vista la lee entera. Los años ya cerrados se MUEVEN a una
# pestaña 'Log AAAA' del mismo Sheet: nada se borra, la pestaña viva queda con el año en curso y los
# años archivados se consultan aquí mismo (selector «Año») y salen en el respaldo. Vive aquí y no en
# sheets_io a propósito: solo usa nombres que sheets_io ya tenía (ver el OJO del 17 nov en CONTEXT.md).
PREFIJO_LOG_ARCHIVO = f"{LOG_SHEET} "
COL_FECHA_HORA_LOG = COLUMNAS_LOG[0]
MAX_FILAS_BITACORA_PANTALLA = 300


@st.cache_resource
def _lock_bitacora():
    return threading.Lock()


def _anio_de_marca(valor):
    """Año de un sello 'AAAA-MM-DD HH:MM:SS' de la bitácora, o None si no se reconoce."""
    texto = str(valor or "").strip()
    return int(texto[:4]) if len(texto) >= 4 and texto[:4].isdigit() and texto[4:5] == "-" else None


def _titulos_bitacora() -> list:
    """['Log', 'Log 2027', 'Log 2026', ...]: la viva primero y los archivos del más nuevo al más viejo."""
    titulos = [h.title for h in _con_reintento(lambda: get_spreadsheet().worksheets())]
    archivos = sorted((t for t in titulos if t.startswith(PREFIJO_LOG_ARCHIVO)
                       and t[len(PREFIJO_LOG_ARCHIVO):].strip().isdigit()), reverse=True)
    return ([LOG_SHEET] if any(_norm(t) == _norm(LOG_SHEET) for t in titulos) else []) + archivos


@st.cache_data(ttl=60, show_spinner=False)
def _leer_bitacora(titulo: str) -> pd.DataFrame:
    """Una pestaña de bitácora completa (la viva o un año archivado), la más reciente arriba."""
    rango = "'" + titulo.replace("'", "''") + "'"
    valores = _con_reintento(lambda: get_spreadsheet().values_get(rango)).get("values", [])
    return _df_desde_valores(valores, COLUMNAS_LOG).iloc[::-1].reset_index(drop=True)


def archivar_bitacora():
    """Mueve las filas de AÑOS ANTERIORES de 'Log' a 'Log AAAA'. Devuelve (ok, mensaje).

    Seguro de repetir: (1) solo toma el bloque del principio con fecha de un año anterior (la
    bitácora se escribe en orden, así que es ahí donde están); (2) a cada archivo le agrega solo lo
    que no tenga ya, así que si algo falla a medias, volver a pulsar no duplica; (3) antes de borrar
    de 'Log' relee ese bloque y comprueba que sigue igual; (4) borra únicamente si el archivo quedó
    completo."""
    if st.session_state.get("rol") != "admin":
        return False, "Solo un administrador puede archivar la bitácora."
    try:
        with _lock_bitacora():
            ss = get_spreadsheet()
            ws = get_worksheet(LOG_SHEET)
            if ws is None:
                return True, "No hay pestaña 'Log' que archivar."
            valores = _con_reintento(lambda: ws.get_all_values()) or []
            if len(valores) < 2:
                return True, "La bitácora está vacía."
            encabezado, filas = valores[0], valores[1:]
            anio_actual = hoy_rd().year
            k = 0
            while k < len(filas) and (_anio_de_marca(filas[k][0] if filas[k] else "") or anio_actual) < anio_actual:
                k += 1
            if k == 0:
                return True, f"No hay registros de años anteriores a {anio_actual}: no hay nada que archivar."
            bloque = filas[:k]
            por_anio = {}
            for f in bloque:
                por_anio.setdefault(_anio_de_marca(f[0]), []).append(f)

            ancho = len(encabezado)

            def _fila(f):
                return tuple((list(f) + [""] * ancho)[:ancho])

            for anio, lista in sorted(por_anio.items()):
                titulo = f"{PREFIJO_LOG_ARCHIVO}{anio}"
                destino = get_worksheet(titulo)
                if destino is None:
                    destino = _con_reintento(lambda: ss.add_worksheet(title=titulo, rows=len(lista) + 10, cols=ancho))
                    _con_reintento(lambda: destino.update(range_name="A1", values=[encabezado],
                                                          value_input_option="RAW"))
                    _refrescar_estructura()
                ya = {_fila(f) for f in (_con_reintento(lambda: destino.get_all_values()) or [])[1:]}
                faltan = [list(_fila(f)) for f in lista if _fila(f) not in ya]
                if faltan:
                    # intentos=1 aquí y al borrar: repetir a ciegas tras un 5xx ya aplicado duplicaría la copia
                    # o borraría registros del año en curso. Volver a pulsar el botón sí es seguro.
                    _con_reintento(lambda: destino.append_rows(faltan, value_input_option="RAW"), intentos=1)
                copiadas = {_fila(f) for f in (_con_reintento(lambda: destino.get_all_values()) or [])[1:]}
                if any(_fila(f) not in copiadas for f in lista):
                    return False, (f"No se pudo comprobar la copia en '{titulo}'. No se borró nada de 'Log'; "
                                   "repite la acción (no duplica).")

            vigente = _con_reintento(lambda: ws.get_all_values()) or []
            if [_fila(f) for f in vigente[1:k + 1]] != [_fila(f) for f in bloque]:
                return False, ("La bitácora cambió mientras se archivaba. La copia quedó hecha y no se borró nada "
                               "de 'Log'; actualiza y repite la acción (no duplica).")
            _con_reintento(lambda: ws.delete_rows(2, k + 1), intentos=1)
    except gspread.exceptions.APIError as e:
        if _codigo_api(e) == 403:
            return False, ("Google rechazó la operación (403): la pestaña 'Log' está protegida y la cuenta de "
                           "servicio no está entre sus editores. No se borró nada.")
        return False, f"Google Sheets rechazó la operación ({e}). No se borró nada de 'Log' que no estuviera copiado."
    _leer_bitacora.clear()
    anios = ", ".join(f"{a} ({len(v)})" for a, v in sorted(por_anio.items()))
    registrar_log("Bitácora archivada", detalle=f"{k} registro(s) movidos a 'Log AAAA': {anios}")
    return True, f"{k} registro(s) archivados por año: {anios}."


def _herramienta_bitacora():
    st.markdown(tb.titulo("Bitácora"), unsafe_allow_html=True)
    st.caption("Movimientos registrados en el Sheet: quién cargó, editó, confirmó una llegada, archivó o "
               "borró, y cuándo. Los años cerrados se guardan en su propia pestaña («Log 2026», …) y se "
               "consultan aquí mismo.")
    estado = getattr(_sio, "estado_bitacora", lambda: {})()
    if estado.get("error"):
        desde = estado.get("desde")
        st.error("La bitácora NO se está guardando"
                 + (f" (desde {desde.strftime('%d/%m/%Y %I:%M %p').lower()}, {estado.get('fallos', 0)} intento(s))"
                    if desde else "") + f": {estado['error']}")
    if st.button("Ver bitácora"):
        st.session_state["ver_log"] = True
    if not st.session_state.get("ver_log"):
        return
    try:
        titulos = _titulos_bitacora()
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer la lista de pestañas: {e}")
        return
    if not titulos:
        st.info("Todavía no hay movimientos registrados.")
        return
    c1, c2 = st.columns([1, 3])
    titulo = c1.selectbox("Año", titulos, key="bitacora_anio",
                          format_func=lambda t: "Año en curso" if t == LOG_SHEET else t[len(PREFIJO_LOG_ARCHIVO):])
    try:
        registros = _leer_bitacora(titulo)
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer '{titulo}': {e}")
        return
    if registros.empty:
        st.info("Todavía no hay movimientos registrados.")
    else:
        c2.markdown(f"<div style='padding-top:1.9rem; color:#6B7280; font-size:0.9rem;'>{len(registros):,} "
                    f"registro(s) en '{esc(titulo)}'" + (f" · se ven los {MAX_FILAS_BITACORA_PANTALLA} más recientes"
                                                         if len(registros) > MAX_FILAS_BITACORA_PANTALLA else "")
                    + "</div>", unsafe_allow_html=True)
        st.dataframe(registros.head(MAX_FILAS_BITACORA_PANTALLA), width="stretch", hide_index=True, height=340)
        st.download_button(f"Descargar '{titulo}' completa (CSV)", lambda: registros.to_csv(index=False).encode("utf-8-sig"), on_click="ignore",
                           file_name=f"bitacora_{titulo.replace(' ', '_')}.csv", mime="text/csv",
                           key=f"dl_bitacora_{titulo}")
    if titulo != LOG_SHEET:
        return
    anteriores = [f for f in registros[COL_FECHA_HORA_LOG] if (_anio_de_marca(f) or hoy_rd().year) < hoy_rd().year] \
        if not registros.empty else []
    if anteriores:
        st.caption(f"{len(anteriores):,} registro(s) de años anteriores siguen en la pestaña 'Log'. Archivarlos los "
                   "mueve a 'Log AAAA' (nada se borra: se consultan en el selector «Año» y salen en el respaldo).")
        if st.button("Archivar años anteriores", key="btn_archivar_bitacora"):
            with st.spinner("Archivando la bitácora…"):
                ok, mensaje = archivar_bitacora()
            if ok:
                avisar_tras_recarga(mensaje)
                st.rerun()
            else:
                st.error(mensaje)


def herramientas(datos: dict):
    _titulo("Herramientas")
    if datos["activos"].empty:
        st.info("No hay embarques activos que revisar.")   # el respaldo y la bitácora sirven igual
    else:
        df = _enriquecer_cacheado(datos["activos"], hoy_rd())
        _herramienta_fechas(df)
        st.divider()
        _herramienta_salud(df, datos["historico"])
    st.divider()
    _herramienta_respaldo()
    st.divider()

    _herramienta_bitacora()

    st.divider()
    st.markdown(tb.titulo("Estructura del Google Sheet"), unsafe_allow_html=True)
    st.caption("Usa esto si creaste o renombraste una pestaña y la app todavía no la ve.")
    if st.button("Releer estructura del Sheet"):
        _refrescar_estructura()
        invalidar_caches()
        avisar_tras_recarga("Estructura del Sheet recargada.")
        st.rerun()

    st.caption(f"Versión de la app: {VERSION_APP} · Umbrales de alerta: " +
               ", ".join(f"{ETIQUETA_CORTA_ETAPA[e]} {d} d" for e, d in sla_etapas().items()
                         if e in ETIQUETA_CORTA_ETAPA))
