"""Órdenes de compra (piloto): reglas puras, lectura, carga masiva, edición y la sección completa."""
import io
from datetime import date, timedelta

import pandas as pd
import pytest
from openpyxl import Workbook

import ordenes as oc
import sheets_io as sio
from conftest import abrir_app, ir, sin_errores

HOY = sio.hoy_rd


def serial(d):
    return (d - sio.EPOCH_SHEETS).days


@pytest.fixture
def ses(libros, monkeypatch):
    """Sheet falso de órdenes conectado a ordenes.py, sesión simulada y bitácora grabada."""
    import streamlit as st
    oc.get_spreadsheet_ordenes = lambda: libros.ORDENES
    # Fuera de `streamlit run` el session_state real no guarda nada: se sustituye por un dict.
    monkeypatch.setattr(st, "session_state", {"rol": "admin", "usuario": "Admin Prueba"})
    monkeypatch.setattr(oc, "ordenes_configurado", lambda: True)
    log = []
    monkeypatch.setattr(sio, "registrar_log", lambda *a, **k: log.append((a, k)))
    libros.log = log
    yield libros


def _t(libros):
    v = oc._leer_valores(libros.ORDENES)
    return oc.tablas(v["o"], v["d"], v["resp"])


def _xlsx(filas, cab=None):
    cab = cab or ["Documento compras", "Posicion", "Material", "Texto breve", "Cantidad de pedido",
                  "Cantidad Despachada", "Fecha documento", "ESTATUS", "TRANSPORTISTA", "FECHA DE LLEGADA - ETA",
                  "PROVEEDOR", "RESPONSABLE", "EMPRESA", "Solicitante"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Desglose"
    ws.append(cab)
    for f in filas:
        ws.append(f)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


# ------------------------------------------------------------ reglas puras
def test_normalizar_estatus():
    assert oc.normalizar_estatus("DESPACHADO A INTRANS") == ("DESPACHADO", "INTRANS", True)
    assert oc.normalizar_estatus("Despachado a DHL") == ("DESPACHADO", "DHL", True)
    assert oc.normalizar_estatus("en transito") == ("EN TRÁNSITO", "", True)
    assert oc.normalizar_estatus("Lo Llena Repuesto") == ("", "", True)
    assert oc.normalizar_estatus("Recibido")[0] == "COMPLETO"
    assert oc.normalizar_estatus("cosa rara") == ("COSA RARA", "", False)
    assert oc.normalizar_estatus_orden("") == ("ABIERTA", True)
    assert oc.normalizar_estatus_orden("completa") == ("COMPLETA", True)
    assert oc.normalizar_estatus_orden("zzz")[1] is False


def test_estatus_derivado():
    f = oc.estatus_derivado
    assert f([], 0) == "Sin líneas" and f([], 3) == "Por cerrar"
    assert f(["COLOCADA", "BACKORDER"], 2) == "Backorder"
    assert f(["COLOCADA", "COLOCADA"], 2) == "Colocada"
    assert f(["COLOCADA", "DESPACHADO"], 2) == "Despacho parcial"
    assert f(["CONFIRMADA", "COLOCADA"], 2) == "En camino"
    assert f(["DESPACHADO"], 1, parcial=True) == "Despachado parcial"
    assert f(["SIN ESTATUS"], 1) == "Sin estatus"


def test_fechas_ambiguas_como_texto_se_detectan_y_las_reales_no():
    assert oc._fecha_texto_ambigua("05/11/2026")
    assert not oc._fecha_texto_ambigua("25/11/2026")
    assert not oc._fecha_texto_ambigua("05-nov-2026")
    assert not oc._fecha_texto_ambigua(46000)


def test_celdas_vacias_y_marcadores():
    for v in ("", None, "  ", "Lo Llena Repuesto", "PENDIENTE", float("nan")):
        assert oc._limpio(v) is None
    assert oc._texto(4300000448.0) == "4300000448"
    assert oc._num("1,250.5") == 1250.5
    with pytest.raises(ValueError):
        oc._num("abc")


# ------------------------------------------------------------ lectura
def _ficha_html(ses, doc):
    d = oc.construir(_t(ses), HOY())
    o = d["ordenes"][d["ordenes"].Doc == doc].iloc[0]
    return oc._seguimiento_html(o, d["lineas"][d["lineas"].Doc == doc])


def test_seguimiento_etapas_tarjetas_y_sin_bloque_donde_esta(ses):
    h = _ficha_html(ses, "4300000448")   # 1 COLOCADA, 1 DESPACHADO (DHL), 1 COMPLETO cerrada
    assert h.count('class="oc-fs ') == 6
    # nombre de la etapa ARRIBA del punto (nm antes de nd) y el chip de quién, vacío si no se sabe
    assert '<div class="who"></div><div class="nm">Colocada</div><div class="nd">' in h
    assert 'oc-fs act"><div class="who"></div><div class="nm">Colocada' in h
    assert 'oc-fs pend"><div class="who"></div><div class="nm">Confirmada' in h
    assert 'oc-fs act"><div class="who"></div><div class="nm">Despachada' in h
    assert 'oc-fs pend"><div class="who"></div><div class="nm">En puerto' in h
    assert 'oc-fs act"><div class="who"></div><div class="nm">Recibida' in h
    assert "1 línea(s)<small>10 uds</small>" in h and "1 línea(s)<small>4 uds</small>" in h
    assert "Dónde está ahora" not in h and "Falta despachar" not in h, "bloque retirado a pedido"
    # ficha v5.29 (opción J): medidor + 4 cifras; ya no hay las 8 tarjetas (fechas y personas van en chips,
    # puerto/almacén/transportista en la tabla de líneas)
    assert 'aria-label="29% despachado"' in h and ">29%</text>" in h
    for k, v in (("Pedidas", "14"), ("Pendientes", "10"), ("Despachadas", "4"), ("Líneas", "2")):
        assert f'{k}</div><div class="b">{v}</div>' in h, k
    assert '<div class="u">1 cerrada(s) no se muestran</div>' in h
    assert "oc-tile" not in h and "oc-chp" not in h
    for k in ("Puerto", "Almacén", "Transportista", "En tránsito"):
        assert k not in h.replace("En tránsito</div>", ""), f"{k} ya no va arriba"


def test_seguimiento_chip_de_quien_hizo_la_etapa(ses):
    d = oc.construir(_t(ses), HOY())
    o = d["ordenes"][d["ordenes"].Doc == "4300000448"].iloc[0]
    h = oc._seguimiento_html(o, d["lineas"][d["lineas"].Doc == "4300000448"], {"COLOCADA": "Arelys Pérez"})
    assert '<div class="who"><span class="oc-who"><i>AP</i>Arelys Pérez</span></div><div class="nm">Colocada' in h
    assert oc._quien("") == ""


def test_seguimiento_avisa_lo_que_falta_y_el_backorder(ses):
    h = _ficha_html(ses, "4300000455")   # BACKORDER + DESPACHADO A INTRANS sin fechas
    assert '<div class="u">1 línea(s) en backorder</div>' in h
    assert 'oc-fs ok"><div class="who"></div><div class="nm">Colocada' in h, "todas las líneas ya la pasaron"
    assert 'oc-fs act"><div class="who"></div><div class="nm">Confirmada' in h
    d = oc.construir(_t(ses), HOY())
    assert oc._chip_eta(d["lineas"][d["lineas"].Doc == "4300000455"]) == '<span class="oc-eta sin">🛬 ETA sin fecha</span>', \
        "algo ya despachado y sin ETA sale en ámbar"


def test_seguimiento_orden_sin_estatus_ni_fechas_no_revienta(ses):
    h = _ficha_html(ses, "4100003641")   # línea sin estatus
    assert h.count('class="oc-fs ') == 6 and "oc-fs act" not in h
    assert 'class="oc-cf c-ped"' in h and "oc-gauge" in h
    d = oc.construir(_t(ses), HOY())
    assert oc._chip_eta(d["lineas"][d["lineas"].Doc == "4100003641"]) == "", "sin nada en camino no hay ETA que avisar"


def test_lectura_y_derivados(ses):
    t = _t(ses)
    assert t["avisos"] == [] and t["faltan_duro"] == []
    d = oc.construir(t, HOY())
    o = d["ordenes"].set_index("Doc")
    assert d["cerradas"] == 1 and "4300000457" not in o.index, "orden COMPLETA no se muestra"
    assert set(o.index) == {"4300000448", "4300000455", "4100003641", "9999999999"}
    assert o.loc["4300000448", "Abiertas"] == 2 and o.loc["4300000448", "Lineas"] == 3, "línea COMPLETO oculta"
    assert o.loc["4300000448", "Derivado"] == "Despacho parcial"
    assert o.loc["4300000455", "Derivado"] == "Backorder" and o.loc["4300000455", "PendUnid"] == 11
    assert o.loc["9999999999", "Responsable"] == oc.SIN_ASIGNAR
    assert o.loc["4100003641", "SinSello"] and o.loc["4100003641", "Dias"] == 10
    assert o.loc["4300000455", "Dias"] == 12 and oc.es_viejo(12) and not oc.es_viejo(2)
    assert any("9999999999" in a for a in d["avisos"]), "huérfana avisada"
    l = d["lineas"]
    assert l[(l.Doc == "4300000455") & (l.Pos == "20")].iloc[0].Transp == "INTRANS", "estatus viejo separado"
    assert oc.kpis(d["ordenes"])["viejas"] == 3


def test_orden_con_todas_las_lineas_completas_se_avisa_no_se_cierra(ses):
    w = ses.ORDENES.hoja("Desglose")
    w.celdas[(2, w.columna("ESTATUS"))] = "COMPLETO"
    w.celdas[(3, w.columna("ESTATUS"))] = "CANCELADO"
    d = oc.construir(_t(ses), HOY())
    assert "4300000448" in d["completas_abiertas"]
    assert d["ordenes"].set_index("Doc").loc["4300000448", "Derivado"] == "Por cerrar"


def test_pestana_o_columna_faltante(ses):
    ses.ORDENES.hojas.remove(ses.ORDENES.hoja("Desglose"))
    oc._leer_remoto.clear()
    r = oc.cargar("x")
    assert len(r["faltan"]) == 1 and "pestaña por responsable" in r["faltan"][0] and r["error"] is None
    ses.ORDENES.agregar("Desglose", [["Algo", "Otro"]])
    t = _t(ses)
    assert t["faltan_duro"], "sin Documento compras / Posición no se puede trabajar"


def test_error_de_google_no_es_excepcion(ses, monkeypatch):
    from fake_gspread import api_error

    def mal():
        raise api_error(403)
    oc.get_spreadsheet_ordenes = mal
    oc._leer_remoto.clear()
    r = oc.cargar("z")
    assert "Editor" in r["error"] and r["o"] == []


# ------------------------------------------------------------ archivo
def test_leer_archivo_valida_y_rechaza(ses):
    f = _xlsx([
        ["4500001", 10, "M1", "Pieza", 10, 0, date(2026, 11, 10), "colocada", "", "", "Prov A", "Ana", "Antillana", "Taller"],
        ["4500001", 20, "M2", "Pieza 2", 5, "", "05/11/2026", "", "", "", "", "", "", ""],          # fecha ambigua (texto)
        ["4500001", 30, "M3", "Pieza 3", -1, "", "", "", "", "", "", "", "", ""],                   # negativa
        ["4500001", 40, "M4", "Pieza 4", 2, "", "", "volando", "", "", "", "", "", ""],             # estatus raro
        ["4500001", 10, "M1", "Repetida", 2, "", "", "", "", "", "", "", "", ""],                    # repetida
        ["", 50, "M5", "Sin doc", 2, "", "", "", "", "", "", "", "", ""],
        ["4500002", 10, "M6", "Con fecha texto", 3, "", "25/11/2026", "DESPACHADO A DHL", "", "", "", "", "", ""],
        ["4500002", 20, "M7", "Placeholder", 3, "Lo Llena Repuesto", "", "PENDIENTE", "", "", "", "", "", ""],
    ])
    r = oc.leer_archivo(f, "x.xlsx")
    ok = {(x["doc"], x["pos"]): x for x in r["lineas"]}
    assert set(ok) == {("4500001", "10"), ("4500002", "10"), ("4500002", "20")}
    motivos = " | ".join(m for *_, m in r["rechazos"])
    for frag in ("ambigua", "negativa", "no reconocido", "repetida", "falta Documento"):
        assert frag in motivos, frag
    assert ok[("4500001", "10")]["fdoc"] == date(2026, 11, 10)
    assert ok[("4500002", "10")]["fdoc"] == date(2026, 11, 25), "25/11 no es ambigua"
    assert ok[("4500002", "10")]["estatus"] == "DESPACHADO" and ok[("4500002", "10")]["transp"] == "DHL"
    assert ok[("4500002", "20")]["desp"] is None and ok[("4500002", "20")]["estatus"] is None
    assert ok[("4500001", "10")]["emp"] == "Antillana Comercial" or ok[("4500001", "10")]["emp"] is None


def test_archivo_sin_encabezados_clave(ses):
    with pytest.raises(ValueError):
        oc.leer_archivo(_xlsx([], cab=["A", "B"]), "x.xlsx")


def test_csv_con_punto_y_coma(ses):
    csv = "Documento compras;Posición;Material;Cantidad de pedido\n4500009;10;MX;7\n".encode("utf-8-sig")
    r = oc.leer_archivo(csv, "a.csv")
    assert r["lineas"][0]["pedida"] == 7 and r["lineas"][0]["doc"] == "4500009"


# ------------------------------------------------------------ plan y escritura
def test_plan_no_borra_ni_pisa_lo_de_repuesto(ses):
    t = _t(ses)
    w = ses.ORDENES.hoja("Desglose")
    w.celdas[(2, w.columna("No. Factura"))] = "F-1"
    t = _t(ses)
    lineas = [
        {"doc": "4300000448", "pos": "10", "fila_excel": 2, "fact": "F-OTRA", "estatus": "CONFIRMADA", "texto": None,
         "eta": date(2026, 12, 1)},
        {"doc": "4300000448", "pos": "20", "fila_excel": 3, "estatus": "DESPACHADO"},          # igual: sin cambio
    ]
    p = oc.planificar(lineas, t, "Admin", "admin")
    assert len(p["cambios"]) == 1 and p["sin_cambio"] == 1
    c = p["cambios"][0]
    assert set(c["cambios"]) == {"estatus", "eta"} and c["conservados"] == ["fact"], "factura de Repuesto no se pisa"
    assert "texto" not in c["cambios"], "vacío del archivo no borra"


def test_aplicar_carga_escribe_idempotente_y_respeta_formulas(ses):
    f = _xlsx([["4500001", 10, "M1", "Pieza", 10, 0, date(2026, 11, 10), "", "", "", "Prov A", "Ana", "Tecnicaribe", "Taller"],
               ["4300000448", 10, "", "", "", 3, "", "CONFIRMADA", "", "", "", "", "", ""]])
    lineas = oc.leer_archivo(f, "x.xlsx")["lineas"]
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert ok, msg
    wd, wo = ses.ORDENES.hoja("Desglose"), ses.ORDENES.hoja("Órdenes")
    # línea nueva en la primera fila libre (10), estatus por defecto, sin tocar PENDIENTE
    assert wd.valor(10, "Documento compras") == "4500001" and wd.valor(10, "Posición") == "10"
    assert wd.valor(10, "ESTATUS") == "COLOCADA" and wd.valor(10, "PENDIENTE / BACKORDER") == ""
    assert wd.valor(10, "Fecha documento") == serial(date(2026, 11, 10)) and wd.valor(10, "Cantidad de pedido") == 10
    # existente actualizada
    assert wd.valor(2, "ESTATUS") == "CONFIRMADA" and wd.valor(2, "Cantidad Despachada") == 3
    # orden nueva con datos del archivo, sello y usuario
    assert wo.valor(6, "DOCUMENTO COMPRAS") == "4500001" and wo.valor(6, "PROVEEDOR") == "Prov A"
    assert wo.valor(6, "ESTATUS ORDEN") == "ABIERTA" and wo.valor(6, "ACTUALIZADO POR") == "Admin Prueba"
    assert wo.valor(6, "FECHA ACTUALIZACIÓN") > serial(HOY()) - 1
    # orden existente: solo sello
    assert wo.valor(2, "ACTUALIZADO POR") == "Admin Prueba" and wo.valor(2, "PROVEEDOR") == "Cummins Inc"
    assert ses.log and ses.log[0][0][0] == "Órdenes: carga masiva"
    # segunda vez: nada nuevo, nada duplicado
    esc = ses.ORDENES.escrituras
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert ok and "nada nuevo" in msg and ses.ORDENES.escrituras == esc
    assert wd.valor(11, "Documento compras") == ""


def test_carga_rol_compras_queda_como_responsable(ses):
    import streamlit as st
    st.session_state["rol"], st.session_state["usuario"] = "compras", "David Tejeda"
    lineas = oc.leer_archivo(_xlsx([["4500777", 10, "M", "P", 1, "", "", "", "", "", "", "", "", ""]]), "x.xlsx")["lineas"]
    assert oc.aplicar_carga(lineas, "x.xlsx")[0]
    wo = ses.ORDENES.hoja("Órdenes")
    assert wo.valor(6, "RESPONSABLE") == "David Tejeda"


def test_aplicar_carga_crece_la_hoja_si_hace_falta(ses):
    ses.ORDENES.hoja("Desglose").row_count = 10          # la fila libre es la 10; 3 nuevas necesitan 12
    lineas = oc.leer_archivo(_xlsx([["45%d" % i, 10, "M", "P", 1, "", "", "", "", "", "", "", "", ""] for i in range(3)]),
                             "x.xlsx")["lineas"]
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert ok, msg
    assert ses.ORDENES.hoja("Desglose").row_count >= 12


def test_viewer_y_taller_no_escriben(ses):
    import streamlit as st
    lineas = oc.leer_archivo(_xlsx([["4500001", 10, "M", "P", 1, "", "", "", "", "", "", "", "", ""]]), "x.xlsx")["lineas"]
    for rol in ("viewer", "taller"):
        st.session_state["rol"] = rol
        ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
        assert not ok and "permiso" in msg
        assert not oc.guardar_edicion("4300000448", {"coment": (None, "x")}, {})[0]
    assert ses.ORDENES.escrituras == 0


def test_falla_de_google_en_carga_se_explica(ses):
    ses.ORDENES.fallar_en = {1: 429}
    lineas = oc.leer_archivo(_xlsx([["4500001", 10, "M", "P", 1, "", "", "", "", "", "", "", "", ""]]), "x.xlsx")["lineas"]
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert ok, "un 429 suelto se reintenta solo"
    ses.ORDENES.fallar_en = {n: 429 for n in range(1, 40)}
    lineas = oc.leer_archivo(_xlsx([["4500002", 10, "M", "P", 1, "", "", "", "", "", "", "", "", ""]]), "x.xlsx")["lineas"]
    antes = ses.ORDENES.hoja("Desglose").matriz()
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert not ok and "limitando" in msg
    assert ses.ORDENES.hoja("Desglose").matriz() == antes, "si Google rechaza, no queda nada a medias"


def test_guardar_edicion_ok_y_completar_oculta(ses):
    doc = "4300000455"
    ok, msg = oc.guardar_edicion(doc, {"est": ("ABIERTA", "COMPLETA"), "coment": (None, "Listo")},
                                 {"10": {"estatus": ("BACKORDER", "CONFIRMADA"), "eta": (None, date(2026, 12, 5))}})
    assert ok, msg
    wo, wd = ses.ORDENES.hoja("Órdenes"), ses.ORDENES.hoja("Desglose")
    assert wo.valor(3, "ESTATUS ORDEN") == "COMPLETA" and wo.valor(3, "COMENTARIO PARA TALLER") == "Listo"
    assert wd.valor(5, "ESTATUS") == "CONFIRMADA" and wd.valor(5, "FECHA DE LLEGADA - ETA") == serial(date(2026, 12, 5))
    d = oc.construir(_t(ses), HOY())
    assert doc not in set(d["ordenes"]["Doc"]) and doc not in set(d["lineas"]["Doc"]), "COMPLETA oculta orden y líneas"
    assert ses.log[-1][0][0] == "Órdenes: editar"


def test_guardar_edicion_conflicto_no_escribe_nada(ses):
    wd = ses.ORDENES.hoja("Desglose")
    wd.celdas[(5, wd.columna("ESTATUS"))] = "EN PUERTO"            # otra persona lo cambió mientras editabas
    esc = ses.ORDENES.escrituras
    ok, msg = oc.guardar_edicion("4300000455", {"coment": (None, "x")},
                                 {"10": {"estatus": ("BACKORDER", "CONFIRMADA")}})
    assert not ok and "Alguien cambió" in msg and ses.ORDENES.escrituras == esc
    assert ses.ORDENES.hoja("Órdenes").valor(3, "COMENTARIO PARA TALLER") == ""


def test_editar_orden_sin_fila_en_ordenes_la_crea(ses):
    ok, msg = oc.guardar_edicion("9999999999", {"resp": (None, "Ana Pérez"), "prov": (None, "ACME")}, {})
    assert ok, msg
    wo = ses.ORDENES.hoja("Órdenes")
    assert wo.valor(6, "DOCUMENTO COMPRAS") == "9999999999" and wo.valor(6, "RESPONSABLE") == "Ana Pérez"


def test_plantilla_se_vuelve_a_leer(ses):
    r = oc.leer_archivo(oc.plantilla_excel(), "plantilla.xlsx")
    assert r["lineas"] == [] and r["rechazos"] == []


# ------------------------------------------------------------ la sección completa
def test_sin_secret_no_hay_seccion(libros):
    at = abrir_app("1111")
    sin_errores(at)
    textos = " ".join(str(b.label) for b in at.button) + " " + " ".join(str(r.options) for r in at.radio)
    assert "Órdenes de compra" not in textos
    ir(at, "Órdenes de compra")           # aunque se fuerce, no hay sección: cae en el Dashboard o similar
    sin_errores(at)


@pytest.mark.parametrize("pin", ["1111", "2222", "333333", "444444"])
def test_seccion_se_ve_con_todos_los_roles(libros, pin):
    at = abrir_app(pin, ordenes=True)
    ir(at, "Órdenes de compra")
    sin_errores(at)
    md = " ".join(m.value for m in at.markdown)
    assert "Órdenes abiertas" in md and "4300000448" in md and "Cummins Inc" in md
    assert "4300000457" not in md, "orden COMPLETA oculta"
    pestanas = [t.label for t in at.tabs]
    assert ("Cargar y actualizar" in pestanas) == (pin in ("1111", "444444"))


def test_admin_ve_avisos_de_datos(libros):
    at = abrir_app("1111", ordenes=True)
    ir(at, "Órdenes de compra")
    assert any("Datos por revisar" in str(e.label) for e in at.expander)


def test_responsable_filtra_y_boton_abre_la_orden(libros):
    at = abrir_app("1111", ordenes=True)
    ir(at, "Órdenes de compra")
    b = [x for x in at.button if x.label == "4300000455"]
    assert b, "una tarjeta por responsable con sus números de orden"
    b[0].click().run()
    sin_errores(at)
    md = " ".join(m.value for m in at.markdown)
    assert "Orden 4300000455" in md and "Bomba" in md and "sin fecha del fabricante" in md


def test_falla_del_sheet_de_ordenes_no_tumba_la_app(libros):
    libros.ORDENES.fallar_en = {}
    libros.ORDENES.hojas.clear()
    at = abrir_app("1111", ordenes=True)
    ir(at, "Órdenes de compra")
    sin_errores(at)
    assert any("le falta" in w.value for w in at.warning)
    ir(at, "Dashboard")
    sin_errores(at)


# ------------------------------------------------------------ camino por puntos en las tablas de líneas
def _puntos(h):
    """Estados de los 6 puntos de UNA celda de ruta, en orden."""
    import re
    return re.findall(r'class="rp (\w+)"', h)


def test_ruta_linea_estados_y_etiqueta():
    assert _puntos(oc._ruta_linea("DESPACHADO")) == ["ok", "ok", "act", "pend", "pend", "pend"]
    h = oc._ruta_linea("DESPACHADO")
    assert '<div class="oc-rl">Despachada</div>' in h
    assert h.count('class="rc ok"') == 2 and h.count('class="rc"') == 3, "el hilo verde llega hasta el punto actual"
    assert _puntos(oc._ruta_linea("COLOCADA")) == ["act", "pend", "pend", "pend", "pend", "pend"]
    assert _puntos(oc._ruta_linea("EN PUERTO")) == ["ok", "ok", "ok", "ok", "act", "pend"]
    assert _puntos(oc._ruta_linea("COMPLETO")) == ["ok", "ok", "ok", "ok", "ok", "act"]


def test_ruta_linea_backorder_en_ambar_y_sin_estatus_en_gris():
    h = oc._ruta_linea("BACKORDER")
    assert _puntos(h) == ["ok", "bo", "pend", "pend", "pend", "pend"]
    assert '<div class="oc-rl bo">Backorder</div>' in h
    h = oc._ruta_linea("")
    assert _puntos(h) == ["pend"] * 6 and '<div class="oc-rl sin">Sin estatus</div>' in h and "rc ok" not in h


def test_tabla_de_lineas_trae_el_camino_la_leyenda_y_todo_centrado(ses):
    d = oc.construir(_t(ses), HOY())
    l = d["lineas"]
    h = oc._tabla_lineas(l)
    assert h.count('<td class="ruta">') == len(l), "una ruta por línea, en lugar de la etiqueta de estatus"
    assert "oc-chip" not in h
    assert h.startswith('<div class="oc-ley">') and "Camino de la mercancía" in h
    for _, nombre in oc.ETAPAS:
        assert nombre in h.split("<table")[0], "la leyenda nombra las 6 etapas"
    # en la ficha la leyenda sobra (ya está el recorrido grande), pero cada línea conserva su ruta
    hf = oc._tabla_lineas(l[l.Doc == "4300000448"], con_orden=False)
    assert "oc-ley" not in hf and hf.count('<td class="ruta">') == 2
    css = oc._CSS
    assert ".oc-t th { color:#fff;" in css and "text-align:center; vertical-align:middle" in css
    assert ".oc-t td.n { font-variant-numeric:tabular-nums; }" in css and "text-align:right" not in css
    assert "linear-gradient(90deg,#2E86DE,#17A2B8)" in css


def _lin(estatus, eta):
    return pd.DataFrame({"Estatus": estatus, "ETA": eta})


def test_chip_eta_dice_cuantas_lineas_tienen_fecha_y_el_rango():
    f = date
    # una sola fecha en 1 de 7 líneas (el caso real de la 4100003641): no puede parecer que vale para toda la orden
    h = oc._chip_eta(_lin(["DESPACHADO"] * 7, [f(2026, 11, 27)] + [None] * 6))
    assert h == '<span class="oc-eta">🛬 Próx. ETA 27/11/2026 · 1 de 7 líneas</span>'
    # todas las líneas con la misma fecha: sin sufijo
    assert oc._chip_eta(_lin(["DESPACHADO"] * 2, [f(2026, 11, 27)] * 2)) == '<span class="oc-eta">🛬 ETA 27/11/2026</span>'
    # fechas distintas: primera → última (la última es cuándo termina de llegar todo) y cobertura
    h = oc._chip_eta(_lin(["DESPACHADO"] * 3, [f(2026, 11, 27), f(2027, 1, 15), None]))
    assert h == '<span class="oc-eta">🛬 ETA 27/11/2026 → 15/01/2027 · 2 de 3 líneas</span>'
    # sin fechas: ámbar solo si hay algo en camino; con líneas aún sin despachar no se dibuja nada
    assert "oc-eta sin" in oc._chip_eta(_lin(["EN PUERTO", "COLOCADA"], [None, None]))
    assert oc._chip_eta(_lin(["COLOCADA", "BACKORDER"], [None, None])) == ""
    assert oc._chip_eta(_lin([], [])) == ""


def test_chips_de_la_ficha_solo_dibujan_lo_que_tiene_dato():
    o = pd.Series({"Responsable": "Daniel Mojica", "Solicitantes": "Yokaira Martes",
                   "Recepcion": date(2026, 7, 20), "Colocacion": date(2026, 7, 21)})
    h = oc._chips_ficha(o)
    for txt in ("👤 Resp. <b>Daniel Mojica</b>", "🗓️ Solicitada <b>20/07/2026</b>", "📝 Colocada <b>21/07/2026</b>"):
        assert txt in h
    assert "Solicita <b>" not in h
    assert not any(k in h for k in ("Puerto", "Almacén", "Transporte", "Actualizado", "sin dato", "sin sello"))
    o2 = pd.Series({"Responsable": "Ana", "Solicitantes": "", "Recepcion": None, "Colocacion": None})
    assert oc._chips_ficha(o2).count("oc-chp") == 1


def test_medidor_dibuja_el_porcentaje_y_no_se_pasa_de_100():
    assert ">53%</text>" in oc._medidor(53) and "despachado</text>" in oc._medidor(53)
    arco = lambda p: float(oc._medidor(p).split('stroke-dasharray="')[1].split()[0])
    assert arco(0) == 0 and arco(100) > arco(53) > arco(10)


def test_ficha_completa_arma_cabecera_camino_chips_y_tabla_con_almacen(ses, monkeypatch):
    d = oc.construir(_t(ses), HOY())
    salida = []
    monkeypatch.setattr(oc.st, "markdown", lambda h, **k: salida.append(h))
    oc._ficha(d["ordenes"][d["ordenes"].Doc == "4300000448"].iloc[0], d["lineas"][d["lineas"].Doc == "4300000448"])
    ficha, tabla = salida
    assert ficha.index("oc-fh") < ficha.index("oc-gauge") < ficha.index("oc-flow") < ficha.index("oc-chips")
    assert "oc-eta" in ficha.split("oc-fh")[1].split("oc-j")[0], "el ETA va en la cabecera, junto al estado"
    assert "oc-barra" not in ficha and "oc-tiles" not in ficha and "unidades despachadas (" not in ficha
    assert "<th>Almacén</th>" in tabla and "<th>Puerto</th>" in tabla and "<th>Transportista</th>" in tabla


def test_tarjeta_por_responsable_dice_lo_mismo_que_la_tarjeta_del_total_y_sin_mayusculas_sueltas(libros):
    """«Backorder / parcial» cuenta también las órdenes despachadas en parte (decisión #37): la tarjeta de cada
    responsable decía solo «Backorder» y no cuadraba con la ficha («Despachado parcial», 0 líneas en backorder).
    Además las etiquetas de las cifras de la ficha y de la tarjeta van en minúscula normal, como el resto del texto."""
    at = abrir_app("1111", ordenes=True)
    ir(at, "Órdenes de compra")
    md = " ".join(m.value for m in at.markdown)
    assert md.count("<span>Backorder / parcial</span>") >= 1 and "<span>Backorder</span>" not in md
    assert "Backorder / parcial" in md
    css = oc._CSS
    assert ".oc-cf .k { font-size:0.8rem; font-weight:700; }" in css
    assert "text-transform:uppercase" not in css.split(".oc-mini span")[1].split("}")[0]
    assert "text-transform:uppercase" not in css.split(".oc-cf .k")[1].split("}")[0]


def test_orden_de_compra_no_deja_mayusculas_sueltas_en_su_css():
    """Etiquetas, tarjetas y encabezados de tabla van en minúscula normal; antes solo algunas iban en MAYÚSCULAS."""
    assert "text-transform:uppercase" not in oc._CSS

# ------------------------------------------------------------ una pestaña por responsable
@pytest.fixture
def ses2(ses):
    import datos
    ses.ORDENES = datos.libro_ordenes_resp()
    oc._leer_remoto.clear()
    return ses


def test_hoja_de_y_asignacion_de_pestanas():
    tit = ["Instrucciones", "Órdenes", "Daniel Mojica", "Yokairis Martes", "Listas", "Desglose", "Notas"]
    assert oc._hoja_de("Yokairis", ["Daniel Mojica", "Yokairis Martes"]) == "Yokairis Martes"
    assert oc._hoja_de("yokairis martes", ["Yokairis Martes"]) == "Yokairis Martes"
    assert oc._hoja_de("Dan", ["Daniel Mojica", "Daniela Peña"]) is None, "ambiguo: no adivina"
    asign, sin = oc._asignar_hojas(tit, ["Daniel Mojica", "Yokairis", "Juan de Dios"])
    assert asign == {"Daniel Mojica": "Daniel Mojica", "Yokairis Martes": "Yokairis Martes"}
    assert sin == ["Juan de Dios"]


def test_lee_las_cuatro_pestanas_y_el_orden_de_columnas(ses2):
    t = _t(ses2)
    assert set(t["hojas"]) == {"Daniel Mojica", "Juan de Dios", "Yokairis Martes", "David Tejeda"}
    assert not t["faltan_duro"]
    ln = t["idx_d"][("4100003641", "10")]
    assert ln["hoja"] == "Daniel Mojica" and ln["resp_hoja"] == "Daniel Mojica"
    assert ln["estatus"] == "DESPACHADO" and ln["estatus2"] == "PARCIAL"        # 1.º y 2.º ESTATUS
    assert ln["transp"] == "LOCCITEC" and ln["almacen"] is None                  # ALMACÉN ≠ ALMACÉN NUESTRO
    assert ln["mat"] == "141132" and ln["nparte"] == "P-141132"                  # Material ≠ No. Parte
    assert ln["pedida"] == 500 and ln["desp"] == 260 and ln["puerto"] == "SI"
    assert t["idx_d"][("4300000448", "30")]["hoja"] == "Juan de Dios"
    assert not any("Notas" in a for a in t["avisos"]), "una pestaña ajena no se lee ni se critica"


def test_el_responsable_es_la_pestana_y_avisa_si_ordenes_dice_otra_cosa(ses2):
    d = oc.construir(_t(ses2), HOY())
    o = d["ordenes"].set_index("Doc")
    assert o.loc["4300000448", "Responsable"] == "Juan de Dios", "Órdenes lo trae vacío: manda la pestaña"
    assert o.loc["4300000455", "Responsable"] == "Yokairis Martes"
    assert o.loc["4300000457", "Responsable"] == "David Tejeda"
    assert bool(o.loc["4300000457", "PorPestana"])
    assert any("4300000457" in a and "Ana Pérez" in a for a in d["avisos"])
    assert not any("4300000455" in a and "Órdenes dice" in a for a in d["avisos"]), "«Yokairis» ya equivale a su pestaña"
    assert set(d["lineas"]["Hoja"]) == {"Daniel Mojica", "Juan de Dios", "Yokairis Martes", "David Tejeda"}


def test_segundo_estatus_incoherente_se_avisa(ses2):
    d = oc.construir(_t(ses2), HOY())
    assert any("4300000457/70" in a and "COMPLETA" in a for a in d["avisos"])
    assert not any("4300000455" in a and "2.º ESTATUS" in a for a in d["avisos"])


def test_carga_manda_cada_linea_nueva_a_la_pestana_de_su_responsable(ses2):
    f = _xlsx([["4500001", 10, "M1", "Pieza", 10, 0, date(2026, 11, 10), "", "", "", "Prov A", "Juan de Dios",
                "Tecnicaribe", "Taller"],
               ["4500002", 10, "M2", "Otra", 3, 0, date(2026, 11, 10), "", "", "", "", "yokairis", "", "Taller"],
               ["4300000457", 80, "M3", "Orden vieja", 2, 0, date(2026, 11, 10), "", "", "", "", "", "", "Taller"],
               ["4500003", 10, "M4", "Sin dueño", 1, 0, "", "", "", "", "", "", "", ""]])
    lineas = oc.leer_archivo(f, "x.xlsx")["lineas"]
    p = oc.planificar(lineas, _t(ses2), "Admin", "admin")
    assert {n["key"]: n["hoja"] for n in p["nuevas"]} == {("4500001", "10"): "Juan de Dios",
                                                          ("4500002", "10"): "Yokairis Martes",
                                                          ("4300000457", "80"): "David Tejeda"}
    assert [x[1] for x in p["sin_destino"]] == ["4500003"] and "RESPONSABLE" in p["sin_destino"][0][3]
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert ok and "sin cargar" in msg, msg
    jd, yk, dt = (ses2.ORDENES.hoja(n) for n in ("Juan de Dios", "Yokairis Martes", "David Tejeda"))
    assert jd.valor(3, "Orden de Compras") == "4500001" and jd.valor(3, "Posición") == "10"
    assert jd.valor(3, "PENDIENTE / BACKORDER") == "" and jd.celdas[(3, 15)] == "COLOCADA"
    assert yk.valor(4, "Orden de Compras") == "4500002"
    assert dt.valor(4, "Orden de Compras") == "4300000457" and dt.valor(4, "Posición") == "80"
    assert len(ses2.ORDENES.hoja("Daniel Mojica").matriz()) == 3, "Daniel no recibió nada"
    wo = ses2.ORDENES.hoja("Órdenes")
    assert wo.valor(6, "DOCUMENTO COMPRAS") == "4500001" and wo.valor(6, "RESPONSABLE") == "Juan de Dios"
    assert wo.valor(7, "DOCUMENTO COMPRAS") == "4500002" and wo.valor(7, "RESPONSABLE") == "Yokairis Martes"
    assert all(wo.valor(i, "DOCUMENTO COMPRAS") != "4500003" for i in range(2, 9))
    # idempotente
    esc = ses2.ORDENES.escrituras
    ok, msg = oc.aplicar_carga(lineas, "x.xlsx")
    assert ok and ses2.ORDENES.escrituras == esc


def test_carga_actualiza_la_linea_en_su_pestana_sin_importar_el_responsable_del_archivo(ses2):
    f = _xlsx([["4300000448", 30, "", "", "", 1, "", "COMPLETO", "", "", "", "Daniel Mojica", "", ""]])
    ok, msg = oc.aplicar_carga(oc.leer_archivo(f, "x.xlsx")["lineas"], "x.xlsx")
    assert ok, msg
    assert ses2.ORDENES.hoja("Juan de Dios").celdas[(2, 15)] == "COMPLETO"
    assert ses2.ORDENES.hoja("Daniel Mojica").matriz()[-1][6] != "4300000448"


def test_compras_sin_responsable_en_el_archivo_cae_en_su_pestana(ses2):
    import streamlit as st
    st.session_state["rol"], st.session_state["usuario"] = "compras", "David Tejeda"
    lineas = oc.leer_archivo(_xlsx([["4500777", 10, "M", "P", 1, "", "", "", "", "", "", "", "", ""]]), "x.xlsx")["lineas"]
    assert oc.aplicar_carga(lineas, "x.xlsx")[0]
    assert ses2.ORDENES.hoja("David Tejeda").valor(4, "Orden de Compras") == "4500777"
    assert ses2.ORDENES.hoja("Órdenes").valor(6, "RESPONSABLE") == "David Tejeda"


def test_editar_escribe_en_la_pestana_de_la_linea_y_no_deja_cambiar_responsable(ses2):
    cam = {"10": {"desp": (260, 300), "estatus2": ("PARCIAL", "COMPLETA"), "coment": (None, "llegó")}}
    ok, msg = oc.guardar_edicion("4100003641", {"coment": (None, "hola taller")}, cam)
    assert ok, msg
    w = ses2.ORDENES.hoja("Daniel Mojica")
    assert w.celdas[(2, 13)] == 300 and w.celdas[(2, 17)] == "COMPLETA" and w.celdas[(2, 23)] == "llegó"
    assert w.celdas[(2, 15)] == "DESPACHADO", "el 1.º ESTATUS no se toca al editar el 2.º"
    assert ses2.ORDENES.hoja("Órdenes").valor(2, "COMENTARIO PARA TALLER") == "hola taller"
    ok, msg = oc.guardar_edicion("4300000448", {"resp": (None, "Daniel Mojica")}, {})
    assert not ok and "pestaña" in msg


def test_editar_detecta_cambio_ajeno_en_la_pestana(ses2):
    ses2.ORDENES.hoja("Yokairis Martes").celdas[(2, 13)] = 1
    ok, msg = oc.guardar_edicion("4300000455", {}, {"10": {"desp": (2, 2 + 1)}})
    assert not ok and "Alguien cambió" in msg


def test_sin_pestana_de_responsable_ni_desglose_no_es_excepcion(ses2):
    for n in ("Daniel Mojica", "Juan de Dios", "Yokairis Martes", "David Tejeda"):
        ses2.ORDENES.hojas.remove(ses2.ORDENES.hoja(n))
    oc._leer_remoto.clear()
    r = oc.cargar("q")
    assert r["error"] is None and r["faltan"] and "Juan de Dios" in r["sin_hoja"]


def test_no_parte_no_se_dibuja_pero_se_puede_buscar(ses2):
    """Dauris pidió quitar la columna (22 dic); el dato se sigue leyendo para la búsqueda."""
    d = oc.construir(_t(ses2), HOY())
    l = d["lineas"]
    assert "NParte" in l.columns and l[l.Doc == "4100003641"].set_index("Pos").loc["10", "NParte"] == "P-141132"
    h = oc._tabla_lineas(l[l.Doc == "4100003641"], con_orden=False)
    assert "No. Parte" not in h and "P-141132" not in h
    o = d["ordenes"].set_index("Doc")
    assert oc._norm("P-141132") in o.loc["4100003641", "Haystack"], "la búsqueda de la Vista general encuentra el No. Parte"


def test_el_encabezado_ya_no_muestra_la_hora_de_lectura():
    # v5.39: se quitó la línea «Sheet de órdenes … leído a las …» (pedido de Dauris).
    import datetime as _dt
    h = _dt.datetime(2026, 11, 25, 21, 40)
    antes = oc._encabezado.__code__
    out = []
    import streamlit as st
    orig = st.markdown
    try:
        st.markdown = lambda t, **k: out.append(t)
        oc._encabezado(h, "Seguimiento_Ordenes_Compra_v3")
        oc._encabezado(h)
    finally:
        st.markdown = orig
    assert all("leído a las" not in t and "eh-sello" not in t for t in out)
    assert oc.NOMBRE_SECCION in out[0]


def _poner_coment(ses2, hoja, fila, texto):
    h = ses2.ORDENES.hoja(hoja)
    col = next(c for (f, c), v in h.celdas.items() if f == 1 and v == "COMENTARIOS")
    h.celdas[(fila, col)] = texto


def test_pendiente_escrito_como_comentario_no_se_borra(ses2):
    """«Pendiente» es marcador de «sin llenar» en las columnas de datos, pero en COMENTARIOS es texto del responsable."""
    _poner_coment(ses2, "Daniel Mojica", 2, "Pendiente")
    _poner_coment(ses2, "Daniel Mojica", 3, "Viene de camino")
    d = oc.construir(_t(ses2), HOY())
    l = d["lineas"][d["lineas"].Doc == "4100003641"].set_index("Pos")
    assert l.loc["10", "Coment"] == "Pendiente" and l.loc["20", "Coment"] == "Viene de camino"
    assert oc._comentario("  Pendiente ") == "Pendiente" and oc._comentario("N/A") == "" and oc._comentario(None) == ""
    assert oc._texto("Pendiente") == "", "en las demás columnas «Pendiente» sigue siendo un marcador de vacío"


def test_vista_general_muestra_los_comentarios_de_las_lineas(ses2):
    """La Vista general solo leía el comentario de la orden (pestaña Órdenes) y dejaba en «—» lo que el Desglose sí mostraba."""
    _poner_coment(ses2, "Daniel Mojica", 2, "Pendiente")
    _poner_coment(ses2, "Daniel Mojica", 3, "Viene de camino")
    _poner_coment(ses2, "Daniel Mojica", 4, "Viene de camino")   # repetido: sale una vez
    d = oc.construir(_t(ses2), HOY())
    o = d["ordenes"].set_index("Doc")
    assert o.loc["4100003641", "ComentLineas"] == "Pendiente · Viene de camino"
    h = oc._tabla_ordenes(d["ordenes"][d["ordenes"].Doc == "4100003641"])
    assert "Pendiente · Viene de camino</td>" in h
    sin = oc._tabla_ordenes(d["ordenes"][d["ordenes"].Doc == "4300000457"])
    assert sin.rstrip().endswith('<td class="v c">—</td></tr></tbody></table></div>')


def test_vista_general_junta_comentario_de_la_orden_con_el_de_las_lineas(ses2):
    _poner_coment(ses2, "Daniel Mojica", 2, "Pendiente")
    ses2.ORDENES.hoja("Órdenes").celdas[(2, 6)] = "Urgente para Taller"
    d = oc.construir(_t(ses2), HOY())
    h = oc._tabla_ordenes(d["ordenes"][d["ordenes"].Doc == "4100003641"])
    assert "Urgente para Taller · Pendiente</td>" in h


def test_resumen_de_comentarios_corta_en_tres_y_dice_cuantos_mas():
    assert oc._resumen_comentarios([]) == ""
    assert oc._resumen_comentarios(["a", "b"]) == "a · b"
    assert oc._resumen_comentarios(["a", "b", "c"]) == "a · b · c"
    assert oc._resumen_comentarios(list("abcde")) == "a · b · c · (+2 más)"


def test_vista_general_sin_columnas_recepcion_ni_lineas(ses2):
    h = oc._tabla_ordenes(oc.construir(_t(ses2), HOY())["ordenes"])
    assert "<th>Recepción</th>" not in h and "<th>Líneas</th>" not in h


def test_ficha_y_lineas_sin_solicitante_repetido(ses2):
    d = oc.construir(_t(ses2), HOY())
    assert "<th>Solicitante</th>" not in oc._tabla_lineas(d["lineas"])
    assert "Solicita <b>" not in oc._chips_ficha(d["ordenes"].iloc[0])


def test_vista_general_sin_columna_actualizado(ses2):
    h = oc._tabla_ordenes(oc.construir(_t(ses2), HOY())["ordenes"])
    assert "<th>Actualizado</th>" not in h
