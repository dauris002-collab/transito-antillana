"""Órdenes de compra (piloto): reglas puras, lectura, carga masiva, edición y la sección completa."""
import io
from datetime import date, timedelta

import pandas as pd
import pytest
from openpyxl import Workbook

import ordenes as oc
import carga_pdf as cp
import flujo_repuesto as fr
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


def test_estatus_de_la_orden_segun_sus_tramos():
    f = oc.derivado_flujo                                # [(paso, estatus de la línea, es el saldo)]
    assert f([(0, "COLOCADA", False), (0, "BACKORDER", False)]) == "Backorder"
    assert f([(0, "COLOCADA", False), (0, "", False)]) == "Colocada"
    assert f([(0, "CONFIRMADA", False), (0, "COLOCADA", False)]) == "Confirmada parcial"
    assert f([(0, "CONFIRMADA", False)]) == "Confirmada"
    assert f([(0, "COLOCADA", False), (1, "DESPACHADO", False)]) == "Despacho parcial"
    assert f([(1, "DESPACHADO", False)]) == "Salió de fábrica"
    assert f([(1, "DESPACHADO", False), (3, "EN TRÁNSITO", False)]) == "En camino"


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
def _detalle(ses, doc):
    d = oc.construir(_t(ses), HOY())
    o = d["ordenes"][d["ordenes"].Doc == doc].iloc[0]
    return oc._detalle_orden(o, d["lineas"][d["lineas"].Doc == doc])


def _fila_orden(ses, doc):
    d = oc.construir(_t(ses), HOY())
    return oc._html_orden(d["ordenes"][d["ordenes"].Doc == doc].iloc[0], d["lineas"][d["lineas"].Doc == doc])


def _fecha(dias: int) -> str:
    """Como sale en pantalla el día de hoy + `dias`: el libro de prueba tiene fechas relativas a hoy."""
    return sio.formato_eta(HOY() + timedelta(days=dias))


def _etapas(h):
    """[(etapa, texto, estado)] del recorrido grande de una orden."""
    import re
    return [(n, t or "", next(e for e in ("final", "falta", "amb", "med", "pend", "ok", "no") if e in c.split()))
            for c, n, t in re.findall(r'<div class="tz-nd ([^"]*)"[^>]*>.*?<i class="tz-ti">(.*?)</i>(?:<small>(.*?)</small>)?', h)]


def test_recorrido_de_la_orden_dice_cuantas_lineas_hay_en_cada_etapa(ses):
    h = _detalle(ses, "4300000448")   # 1 COLOCADA, 1 DESPACHADO con embarque (DHL), 1 COMPLETO cerrada
    assert [e for e in _etapas(h) if e[1]] == [("Colocada", _fecha(-28), "ok"), ("Embarcada", "1 línea", "med"),
                                              ("Almacén", "1 línea", "med")]
    assert _etapas(h)[1] == ("Salió de fábrica", "", "med"), "una ya salió y la otra no: verde a medias"
    assert "Colocación</small>" not in h, "la fecha ya está en la ruta"
    assert [e[0] for e in _etapas(h)] == list(fr.NOMBRES)
    assert "4 de 14 (29%)" in h, "unidades despachadas"
    assert "1 línea completa o cancelada no se muestra." in h


def test_recorrido_avisa_el_backorder_y_el_eta_que_falta(ses):
    h = _detalle(ses, "4300000455")   # BACKORDER (2 de 5 enviadas) + DESPACHADO A INTRANS sin fechas
    e = _etapas(h)
    assert e[0][1:] == (_fecha(-18), "ok"), "colocada, con su fecha"
    assert e[1] == ("Salió de fábrica", "2 líneas, 1 en backorder", "amb"), "lo que el proveedor debe no ha salido"
    assert "ETA</small>sin fecha" in h, "algo ya despachado y sin ETA se dice"


def test_recorrido_de_orden_sin_estatus_ni_fechas_no_revienta(ses):
    h = _detalle(ses, "4100003641")   # línea sin estatus: igual está colocada
    assert [x[2] for x in _etapas(h)] == ["ok"] + ["no"] * 9
    assert "Sin estatus" not in h and "ETA</small>" not in h, "sin nada en camino no hay ETA que avisar"
    fila = _fila_orden(ses, "4100003641")
    assert "Colocada" in fila.split("</summary>")[0] and "Etapa</span>" not in h, "la etapa se dice en la fila; dentro no se repite"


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
    assert "4300000448" in md and "Cummins Inc" in md
    assert "4300000457" not in md, "orden COMPLETA oculta"
    pestanas = [t.label for t in at.tabs]
    assert ("Cargar y actualizar" in pestanas) == (pin in ("1111", "444444"))


def test_admin_ve_avisos_de_datos(libros):
    at = abrir_app("1111", ordenes=True)
    ir(at, "Órdenes de compra")
    assert any("Datos por revisar" in str(e.label) for e in at.expander)


def _seccion(pin="1111"):
    at = abrir_app(pin, ordenes=True)
    ir(at, "Órdenes de compra")
    sin_errores(at)
    return at


def _md(donde):
    return " ".join(m.value for m in donde.markdown)


def _clic(at, clave):
    next(b for b in at.button if str(b.key) == clave).click().run()
    sin_errores(at)


def test_por_responsable_trae_sus_ordenes_con_lineas_y_comentarios(libros):
    at = _seccion()
    md = _md(at.tabs[1])
    assert "4300000455" in md and "Bomba" in md and "sin fecha del fabricante" in md


def test_por_responsable_salen_todos_los_de_listas_aunque_tengan_cero(libros):
    import datos
    libros.ORDENES = datos.libro_ordenes_resp()
    h = libros.ORDENES.hoja("Juan de Dios")
    for f, c in [k for k in h.celdas if k[0] > 1]:
        del h.celdas[(f, c)]                       # tiene pestaña en Listas, pero ninguna orden
    oc._leer_remoto.clear()
    at = _seccion()
    md = _md(at.tabs[1])
    equipo = [n for n in oc._leer_valores(libros.ORDENES)["resp"].values() if n]
    assert "Juan de Dios" in equipo and len(equipo) > 1
    assert all(f"<b>{n}</b>" in md for n in equipo) and "Sin órdenes abiertas." in md
    csv = [str(b.key) for b in at.tabs[1].get("download_button")]
    assert csv and not [k for k in csv if oc._slug("Juan de Dios") in k], "sin órdenes no hay nada que descargar"


def test_la_tabla_general_no_trae_recepcion_lineas_ni_actualizado(libros):
    md = _md(_seccion().tabs[0])
    cabeza = md.split("<details class=\"tb-f\"")[0]
    assert "<span>Orden</span>" in cabeza, "la prueba mira el encabezado de verdad"
    assert not [x for x in ("Recepción", "Líneas", "Actualizado") if x in cabeza]
    assert not [fila for fila in md.split("<summary>")[1:] if ">hace " in fila.split("</summary>")[0]]


def test_contenedores_de_ordenes_filtran_la_lista(libros):
    at = _seccion()
    claves = [str(b.key) for b in at.tabs[0].button if str(b.key).startswith("tbk")]
    nombres = [str(b.label).split("\n\n")[0] for b in at.tabs[0].button if str(b.key) in claves]
    assert nombres == ["Abiertas", "Sin despachar", "Backorder o parcial", "En camino", "Sin actualizar"]
    todas = _md(at.tabs[0]).count('"tb-g tb-gO"')
    _clic(at, claves[2])
    md = _md(at.tabs[0])
    n = int(str(next(b for b in at.button if str(b.key) == claves[2]).label).split("\n\n")[1])
    assert md.count('"tb-g tb-gO"') == n < todas and "4300000455" in md
    _clic(at, claves[2])
    assert _md(at.tabs[0]).count('"tb-g tb-gO"') == todas, "el segundo toque lo quita"


@pytest.mark.parametrize("pin,puede", [("1111", True), ("444444", True), ("2222", False)])
def test_actualizar_orden_en_la_fila_solo_para_quien_escribe(libros, pin, puede):
    at = _seccion(pin)
    assert bool([b for b in at.tabs[0].button if str(b.label) == "Actualizar orden"]) == puede


def test_actualizar_orden_desde_la_fila_guarda_el_comentario(libros):
    at = _seccion()
    hoja = libros.ORDENES.hoja("Órdenes")
    antes = dict(hoja.celdas)
    fila = next(f for (f, c), v in antes.items() if oc._texto(v) == "4300000455")
    next(b for b in at.tabs[0].button if str(b.label) == "Actualizar orden" and "4300000455" in str(b.key)).click().run()
    sin_errores(at)
    at.tabs[0].text_area[0].set_value("Urgente para Taller").run()
    next(b for b in at.tabs[0].button if str(b.label) == "Guardar cambios").click().run()
    sin_errores(at)
    cambiadas = {k for k in set(antes) | set(hoja.celdas) if antes.get(k) != hoja.celdas.get(k)}
    assert "Urgente para Taller" in [hoja.celdas.get(k) for k in cambiadas] and {f for f, _ in cambiadas} == {fila}
    assert not at.tabs[0].text_area, "al guardar se cierra el formulario"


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
    """Los 6 puntos de la ruta pequeña, en orden: V verde, A ámbar, - gris (los mismos colores de trazabilidad)."""
    import re
    import trazabilidad as tz
    color = {tz._COLOR_MINI["ok"][0]: "V", tz._COLOR_MINI["amb"][1]: "A"}   # el aro verde (a medias) también es V
    return "".join(color.get(b, color.get(a, "-")) for a, b in re.findall(r'<circle [^>]*fill="(.*?)" stroke="(.*?)"', h))


def test_ruta_de_una_linea_llega_hasta_su_etapa():
    ruta = lambda ln: _puntos(fr.mini(fr.pasos_linea(ln, None)))
    assert ruta({"estatus": "COLOCADA"}) == "V---------"
    assert ruta({"estatus": None}) == "V---------", "sin estatus igual está colocada"
    assert ruta({"estatus": "CONFIRMADA", "desp": 1}) == "VV--------", "lo despachado manda sobre el estatus"
    assert ruta({"consol": HOY()}) == "VVV-------"
    assert ruta({"estatus": "EN TRÁNSITO"}) == "VVVV------"
    assert oc._etapa(0, "BACKORDER") == "Backorder" and oc._etapa(0, "CONFIRMADA") == "Confirmada"
    assert oc._etapa(1, "CONFIRMADA") == "Salió de fábrica"


def _lin(estatus, eta):
    return pd.DataFrame({"Estatus": estatus, "ETA": eta})


def test_eta_de_la_orden_dice_cuantas_lineas_tienen_fecha_y_el_rango():
    f = date
    # una sola fecha en 1 de 7 líneas (el caso real de la 4100003641): no puede parecer que vale para toda la orden
    assert oc._texto_eta(_lin(["DESPACHADO"] * 7, [f(2026, 11, 27)] + [None] * 6)) == "27 nov 2026 (1 de 7)"
    # todas las líneas con la misma fecha: sin sufijo
    assert oc._texto_eta(_lin(["DESPACHADO"] * 2, [f(2026, 11, 27)] * 2)) == "27 nov 2026"
    # fechas distintas: primera a última (la última es cuándo termina de llegar todo) y cobertura
    assert oc._texto_eta(_lin(["DESPACHADO"] * 3, [f(2026, 11, 27), f(2027, 1, 15), None])) == "27 nov 2026 a 15 ene 2027 (2 de 3)"
    # sin fechas: se avisa solo si hay algo en camino
    assert oc._texto_eta(_lin(["EN PUERTO", "COLOCADA"], [None, None])) == "sin fecha"
    assert oc._texto_eta(_lin(["COLOCADA", "BACKORDER"], [None, None])) == ""
    assert oc._texto_eta(_lin([], [])) == ""


def test_backorder_dice_lo_mismo_en_el_total_y_por_responsable(libros):
    """El contenedor cuenta también las órdenes despachadas en parte (decisión #37): nunca dice solo «Backorder»."""
    at = _seccion()
    nombres = [str(b.label).split("\n\n")[0] for b in at.button if "\n\n" in str(b.label)]
    assert "Backorder o parcial" in nombres and "Backorder" not in nombres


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


def test_no_parte_ni_solicitante_se_dibujan_pero_se_pueden_buscar(ses2):
    """Dauris pidió quitarlos (22 dic); se siguen leyendo para la búsqueda y el CSV."""
    d = oc.construir(_t(ses2), HOY())
    l = d["lineas"]
    r = l[(l.Doc == "4100003641") & (l.Pos == "10")]
    assert r.iloc[0]["NParte"] == "P-141132" and "Solicitante" in l.columns
    todo = oc._lista_lineas(r) + oc._html_linea(next(r.itertuples())) + _detalle(ses2, "4100003641")
    for fuera in ("P-141132", "No. Parte", "Solicita"):
        assert fuera not in todo, fuera
    o = d["ordenes"].set_index("Doc")
    assert oc._norm("P-141132") in o.loc["4100003641", "Haystack"], "la búsqueda de la Vista general encuentra el No. Parte"


def test_el_encabezado_ya_no_muestra_la_hora_de_lectura(libros):
    # v5.39: se quitó la línea «Sheet de órdenes … leído a las …» (pedido de Dauris).
    md = _md(_seccion())
    assert "leído a las" not in md and f'eh-titulo">{oc.NOMBRE_SECCION}' in md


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
    """La Vista general solo leía el comentario de la orden (pestaña Órdenes) y callaba lo que el Desglose sí mostraba."""
    _poner_coment(ses2, "Daniel Mojica", 2, "Pendiente")
    _poner_coment(ses2, "Daniel Mojica", 3, "Viene de camino")
    _poner_coment(ses2, "Daniel Mojica", 4, "Viene de camino")   # repetido: sale una vez
    d = oc.construir(_t(ses2), HOY())
    o = d["ordenes"].set_index("Doc")
    assert o.loc["4100003641", "ComentLineas"] == "Pendiente · Viene de camino"
    assert "Comentarios de las líneas: <b>Pendiente · Viene de camino</b>" in _detalle(ses2, "4100003641")
    assert "Comentario" not in _detalle(ses2, "4300000457")


def test_vista_general_junta_comentario_de_la_orden_con_el_de_las_lineas(ses2):
    _poner_coment(ses2, "Daniel Mojica", 2, "Pendiente")
    ses2.ORDENES.hoja("Órdenes").celdas[(2, 6)] = "Urgente para Taller"
    h = _detalle(ses2, "4100003641")
    assert "Comentario para Taller: <b>Urgente para Taller</b>" in h and "Comentarios de las líneas: <b>Pendiente</b>" in h


def test_resumen_de_comentarios_corta_en_tres_y_dice_cuantos_mas():
    assert oc._resumen_comentarios([]) == ""
    assert oc._resumen_comentarios(["a", "b"]) == "a · b"
    assert oc._resumen_comentarios(["a", "b", "c"]) == "a · b · c"
    assert oc._resumen_comentarios(list("abcde")) == "a · b · c · (+2 más)"


# ----------------------------- flujo de repuesto ------------------------------
def _principal(**kw):
    """Lo que `sio.cargar_todo` entrega, con un embarque activo y uno recibido."""
    activos = pd.DataFrame([{sio.COL_BL: "AWB-1", sio.COL_ETA: "01/12/2026", sio.COL_LLEGO: "SI",
                             sio.COL_FECHA_DECLARACION: "03/12/2026", **kw}])
    historico = pd.DataFrame([{sio.COL_BL: "BL-9", sio.COL_ETA: "01/10/2026", sio.COL_FECHA_ALMACEN: "09/10/2026",
                               "Fecha_Liquidado": "20/10/2026"}])
    return {"activos": activos, "historico": historico}


def test_el_bl_trae_puerto_declaracion_pagos_y_liquidacion_desde_cargas():
    cargos = {sio._norm("AWB-1"): {"impuestos": True, "ep": False,
                                   "adicionales": [("FLETE", True), ("TRANSPORTE", False)]}}
    cargas = fr.indice_cargas(_principal(), cargos)
    info, perdidos = fr.info_de("awb-1", cargas, {})
    assert not perdidos and fr.rango_info(info) == fr.DECLARADA
    pasos = fr.pasos_linea({}, info)
    assert [p[2] for p in pasos] == ["ok"] * 7 + ["amb", "no", "no"]
    assert pasos[7][1] == "1 de 2" and fr.pago_pendiente(info) == "Faltan adicionales"
    recibido, _ = fr.info_de("BL-9", cargas, {})
    assert fr.rango_info(recibido) == fr.LIQUIDADA


def test_bl_sin_llegada_confirmada_queda_embarcado_y_varios_bl_manda_el_mas_atrasado():
    cargas = fr.indice_cargas(_principal(**{sio.COL_LLEGO: "", sio.COL_FECHA_DECLARACION: ""}), {})
    info, _ = fr.info_de("AWB-1", cargas, {})
    assert fr.rango_info(info) == fr.EMBARCADA and fr.pasos_linea({}, info)[4][1] == "ETA 01 dic"
    partido, perdidos = fr.info_de("BL-9 / AWB-1 / NADA", cargas, {})
    assert fr.rango_info(partido) == fr.EMBARCADA and perdidos == ["NADA"]


CAB_FLUJO = ["FECHA SALIDA DE FÁBRICA", "FECHA EN CONSOLIDADOR", "BL / GUÍA"]


def _con_flujo(ses2, bl="AIR-1"):
    """El libro por responsable con las columnas nuevas, la pestaña Embarques y un BL en la primera línea."""
    hoja = ses2.ORDENES.hoja("Daniel Mojica")
    n = len(hoja.get_all_values()[0])
    hoja.col_count = n + 3
    for j, nombre in enumerate(CAB_FLUJO, start=n + 1):
        hoja.celdas[(1, j)] = nombre
    if bl:
        hoja.celdas[(2, n + 3)] = bl
    ses2.ORDENES.agregar("Embarques", [["BL / GUÍA", "FECHA LLEGADA A PUERTO", "DECLARACIÓN", "IMPUESTOS PAGADOS"],
                                       ["AIR-1", serial(HOY()), "No aplica", ""]])
    oc._leer_remoto.clear()
    return ses2


def test_embarques_cubre_los_aereos_y_cargas_manda_si_tiene_el_bl(ses2):
    _con_flujo(ses2)
    v = oc._leer_valores(ses2.ORDENES)
    t = oc.tablas(v["o"], v["d"], v["resp"], v["e"])
    assert "Embarques" not in t["hojas"]
    d = oc.construir(t, HOY())
    ln = d["lineas"][(d["lineas"].Doc == "4100003641") & (d["lineas"].Pos == "10")].iloc[0]
    assert ln.Etapa == "Declarada" and ln.Pasos[5][1] == "No aplica"
    cargas = fr.indice_cargas({"activos": pd.DataFrame([{sio.COL_BL: "AIR-1"}])}, {})
    d = oc.construir(t, HOY(), cargas)
    assert d["lineas"][d["lineas"].Pos == "10"].iloc[0].Etapa == "Embarcada", "manda la plataforma"


def test_bl_mal_escrito_se_avisa(ses2):
    _con_flujo(ses2, bl="NO-EXISTE")
    v = oc._leer_valores(ses2.ORDENES)
    d = oc.construir(oc.tablas(v["o"], v["d"], v["resp"], v["e"]), HOY())
    assert any("NO-EXISTE (orden 4100003641)" in a for a in d["avisos"])


def test_linea_despachada_en_parte_se_dibuja_en_dos_tramos(ses2):
    d = oc.construir(_t(ses2), HOY())
    h = oc._lista_lineas(d["lineas"][d["lineas"].Doc == "4100003641"])
    assert h.count("saldo por despachar") == 2 and "Saldo pendiente" in h
    assert d["lineas"][d["lineas"].Doc == "4100003641"].Pedida.sum() == 549, "partir el dibujo no duplica cantidades"


def test_datos_de_un_embarque_se_aplican_a_todas_las_lineas(libros):
    import datos
    libros.ORDENES = datos.libro_ordenes_resp()
    _con_flujo(libros, bl="")
    at = abrir_app("1111", ordenes=True)
    ir(at, "Órdenes de compra")
    next(s for s in at.selectbox if s.key == "oc_e_doc").set_value("4100003641").run()
    next(t for t in at.text_input if str(t.key).startswith("oc_lb_4100003641")).input("AIR-1")
    next(c for c in at.checkbox if str(c.key).startswith("oc_lt_4100003641")).check()
    next(b for b in at.button if b.label == "Guardar cambios").click().run()
    sin_errores(at)
    assert [f[-1] for f in libros.ORDENES.hoja("Daniel Mojica").get_all_values()[1:3]] == ["AIR-1", "AIR-1"]


# ------------------------------------------------ v6.3: sin repetir campos
def _lin_v63(**k):
    """Líneas mínimas con el recorrido ya calculado, como las entrega `construir`."""
    base = dict(Doc="1", Pos="10", Material="M", Texto="Filtro", Pedida=10.0, Desp=0.0, Pend=10.0, Estatus="", Transp="", BL="",
                Pago="", ETA=None)
    n = max([len(v) for v in k.values() if isinstance(v, list)] or [1])
    filas = [{c: (k[c][i] if isinstance(k.get(c), list) else k.get(c, v)) for c, v in base.items()} for i in range(n)]
    for f in filas:
        ln = {"estatus": f["Estatus"], "desp": f["Desp"]}
        f["Rango"], f["Pasos"] = fr.rango_linea(ln, None), fr.pasos_linea(ln, None)
        f["Etapa"] = oc._etapa(f["Rango"], f["Estatus"])
    return pd.DataFrame(filas)


def _cabeza(h):
    import re
    return re.findall(r"<span>(.*?)</span>", h.split("</div>")[0])


def test_lineas_de_la_orden_solo_traen_columnas_que_dicen_algo_nuevo():
    assert _cabeza(oc._lista_lineas(_lin_v63(Estatus=["", ""]))) == ["Material", "Pedida"]
    assert _cabeza(oc._lista_lineas(_lin_v63(Estatus=["COLOCADA", "CONFIRMADA"]))) == ["Material", "Pedida", "Etapa"]
    todo = _lin_v63(Estatus=["DESPACHADO", "BACKORDER"], Desp=[10.0, 0.0], Pend=[0.0, 10.0], Transp=["DHL", ""], ETA=[date(2027, 1, 5), None])
    assert _cabeza(oc._lista_lineas(todo)) == ["Material", "Pedida", "Despachada", "Pendiente", "Etapa", "Consolidador y BL", "ETA"]
    # un BL o un pago pendiente nunca se callan, aunque todas las líneas estén en la misma etapa
    h = oc._lista_lineas(_lin_v63(BL=["AWB-1", "AWB-1"], Pago="Faltan impuestos"))
    assert _cabeza(h) == ["Material", "Pedida", "Etapa", "Consolidador y BL"] and "AWB-1" in h and "Faltan impuestos" in h
    # ni lo despachado en parte: sale en dos tramos, con su saldo
    h = oc._lista_lineas(_lin_v63(Estatus="DESPACHADO", Desp=4.0, Pend=6.0))
    assert "Pendiente" in _cabeza(h) and "Etapa" in _cabeza(h) and "saldo por despachar" in h


def test_desglose_de_una_orden_muestra_la_posicion_y_no_repite_columnas():
    nombres = lambda v, una: [c for c, *_ in oc._columnas_desglose(v, una)]   # noqa: E731
    assert nombres(_lin_v63(), True) == ["Posición", "Material", "Descripción", "Pedida", "Etapa"]
    assert nombres(_lin_v63(Desp=2.0, Pend=8.0, ETA=date(2027, 1, 5)), False) == [
        "Orden", "Material", "Descripción", "Pedida", "Despachada", "Pendiente", "Etapa", "ETA"]


def test_el_recorrido_completo_de_cada_linea_se_ve_al_abrirla_en_desglose(libros):
    detalle = _md(_seccion().tabs[2]).split('<div class="tb-det">')[1]
    assert all(f'<i class="tz-ti">{n}</i>' in detalle for n in fr.NOMBRES)


def test_por_responsable_no_repite_los_contenedores_de_vista_general(libros):
    at = _seccion()
    assert not [b for b in at.tabs[1].button if str(b.key).startswith("tbk")]
    assert "Sin despachar" in _md(at.tabs[1]), "los mismos números, por persona, siguen en la tabla"


# ------------------------------------------------------------ carga desde el PDF de SAP (datos inventados)
def _pdf(renglones: list) -> bytes:
    """PDF mínimo de una página. `renglones` = [[(x, texto), …], …], de arriba abajo."""
    esc = lambda t: t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")   # noqa: E731
    ops = "".join(f"BT /F1 7 Tf 1 0 0 1 {x} {800 - 14 * n} Tm ({esc(t)}) Tj ET\n"
                  for n, renglon in enumerate(renglones) for x, t in renglon).encode("cp1252")
    objetos = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(ops), ops),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    salida, posiciones = bytearray(b"%PDF-1.4\n"), []
    for n, cuerpo in enumerate(objetos, start=1):
        posiciones.append(len(salida))
        salida += b"%d 0 obj\n%s\nendobj\n" % (n, cuerpo)
    xref = len(salida)
    salida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    salida += b"".join(b"%010d 00000 n \n" % p for p in posiciones)
    salida += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objetos) + 1, xref)
    return bytes(salida)


def _oc_pdf(doc="4100009999", solicita="SOLICITADO POR: YOKAIRA MARTES SOLICITADO PARA: CLIENTE DE PRUEBA VIA: AEREO",
            total="1,250.50", fecha="11/18/2026") -> bytes:
    def item(pos, mat, antiguo, texto, cant, precio, importe):
        return [(24, pos), (45, mat), (94, antiguo), (159, texto), (388, cant), (422, "UN"), (460, precio), (520, importe)]
    return _pdf([
        [(52, "Purchase order")],
        [(18, "Empresa Document")],
        [(18, "INTERNATIONAL TRUCK & ENG.CORP."), (306, f"number : {doc}")],
        [(18, "4201 CALLE INVENTADA"), (306, f"Document date : {fecha}")],
        [(306, "Consigned To : La Antillana Comercial, S.A.")],
        [(17, "Comments")],
        [(22, solicita)],
        [(21, "The supplier must send his invoice.")],
        [(22, "Item"), (44, "Material"), (94, "Mat. antigüo"), (159, "Description"), (377, "Quantity"), (499, "Net amount")],
        item("10", "100001", "ABC123456789", "FILTRO DE PRUEBA", "10.00", "100.00", "1,000.00"),
        [(94, "X")],
        item("20", "100002", "", "CONDENSADOR DE PRUEBA CON DESCRIPCION MUY LARGA 123", "2.00", "125.25", "250.50"),
        [(463, "_______________")],
        [(220, "Total net value excl. tax"), (503, total)],
    ])


def test_pdf_de_sap_se_lee_completo():
    r = cp.leer_oc(_oc_pdf())
    assert (r["doc"], r["proveedor"], r["solicitante"], r["cliente"]) == \
        ("4100009999", "International", "YOKAIRA MARTES", "CLIENTE DE PRUEBA")
    assert r["fdoc"].isoformat() == "2026-11-18"
    a, b = r["lineas"]
    assert (a["pos"], a["mat"], a["matant"], a["texto"], a["pedida"]) == ("10", "100001", "ABC123456789X",
                                                                          "FILTRO DE PRUEBA", 10.0)
    assert b["pedida"] == 2.0 and b["texto"].endswith("MUY LARGA 123") and b["matant"] == ""
    assert cp.leer_oc(_oc_pdf(fecha="05.11.2026"))["fdoc"].isoformat() == "2026-11-05"


def test_pdf_que_no_cuadra_con_su_total_no_se_carga():
    with pytest.raises(ValueError, match="suman 1,250.50"):
        cp.leer_oc(_oc_pdf(total="1,999.00"))
    with pytest.raises(ValueError):
        cp.leer_oc(b"esto no es un pdf")


def test_solicitante_del_pdf_a_su_pestana():
    equipo = ["Daniel Mojica", "Yokairis Martes", "David Tejeda", "Gabriel Cruz"]
    assert cp.responsable_de("DAVID TEJADA", equipo) == "David Tejeda"
    assert cp.responsable_de("Gabriel Cruz / Yokaira Martes", equipo) == "Yokairis Martes"
    assert cp.responsable_de("David Ventura", equipo) is None and cp.responsable_de("", equipo) is None
    con_juan = equipo + ["Juan de Dios"]
    assert cp.responsable_de("JUAN DE DIOS APELLIDO", con_juan) == "Juan de Dios"
    assert cp.responsable_de("Juan de la Cruz", con_juan) is None and cp.responsable_de("Juan Pérez", con_juan) is None
    assert cp.proveedor_limpio("CASCADE CORPORATION") == "Cascade"
    for texto in ("SOL. P . # 10999999", "sol. 10999999", "Pedido: 10999999 POS 10"):
        assert cp.datos_del_comentario("SOLICITADO POR: X VIA: MARITIMO " + texto)["nosol"] == "10999999", texto
    assert cp.proveedor_limpio("HITACHI CONSTRUCTION MACHINERY AMERICAS INC.") == "Hitachi"
    assert cp.proveedor_limpio("Otro Suplidor SRL") == "Otro Suplidor SRL"


def test_subir_el_pdf_llena_el_sheet_en_la_pestana_de_quien_solicito(ses2):
    tabs = [h for h, i in _t(ses2)["hojas"].items() if i["resp"]]
    leido = oc.leer_pdfs([("oc.pdf", _oc_pdf())], tabs)
    plan = oc.planificar(leido["lineas"], _t(ses2), "Otra Persona", "compras")
    assert not leido["rechazos"] and not plan["sin_destino"] and oc.solo_agrega(plan)
    ok, msg = oc.aplicar_carga(leido["lineas"], "oc.pdf", solo_agregar=True)
    assert ok, msg
    t = _t(ses2)
    ln = t["idx_d"][("4100009999", "10")]
    assert ln["hoja"] == "Yokairis Martes" and ln["cliente"] == "CLIENTE DE PRUEBA" and ln["pedida"] == 10
    assert ln["matant"] == "ABC123456789X" and ln["estatus"] == "COLOCADA"
    o = t["idx_o"]["4100009999"]
    assert o["prov"] == "International" and o["emp"] == "Antillana Comercial" and o["resp"] == "Yokairis Martes"
    otra = oc.planificar(leido["lineas"], t, "Otra Persona", "compras")
    assert not otra["hay_cambios"], "subirlo dos veces no duplica"


def test_pdf_de_alguien_sin_pestana_no_se_le_asigna_a_quien_lo_sube(ses2):
    tabs = [h for h, i in _t(ses2)["hojas"].items() if i["resp"]]
    leido = oc.leer_pdfs([("oc.pdf", _oc_pdf(solicita="SOLICITADO POR: PERSONA NUEVA VIA: AEREO"))], tabs)
    plan = oc.planificar(leido["lineas"], _t(ses2), "Daniel Mojica", "compras")
    assert not plan["nuevas"] and len(plan["sin_destino"]) == 2 and "PERSONA NUEVA" in plan["sin_destino"][0][3]


def test_guardado_automatico_no_pisa_lo_ya_escrito(ses2):
    tabs = [h for h, i in _t(ses2)["hojas"].items() if i["resp"]]
    lineas = oc.leer_pdfs([("oc.pdf", _oc_pdf())], tabs)["lineas"]
    assert oc.aplicar_carga(lineas, "oc.pdf")[0]
    lineas[0]["pedida"] = 7.0
    assert not oc.solo_agrega(oc.planificar(lineas, _t(ses2), "Admin", "admin"))
    ok, _ = oc.aplicar_carga(lineas, "oc.pdf", solo_agregar=True)
    assert not ok and _t(ses2)["idx_d"][("4100009999", "10")]["pedida"] == 10


def _orden_de(*lns, **orden):
    """(orden, líneas abiertas) mínimas para dibujar su recorrido."""
    df = pd.DataFrame([{"Desp": 0, "Pend": 1, "Estatus": ln.get("estatus") or "", "Rango": fr.rango_linea(ln, None),
                        "Etapa": "", "Pasos": fr.pasos_linea(ln, None)} for ln in lns])
    datos = {"Lineas": len(lns), "Abiertas": len(lns), "Colocacion": date(2026, 11, 5)} | orden
    return pd.Series(datos), df


def test_cada_avance_de_la_orden_se_pone_en_verde():
    """v6.7: verde lleno si todas las líneas pasaron, aro verde si solo una parte; en grande y en pequeño."""
    f, c = date(2026, 11, 20), date(2026, 11, 28)
    estados = lambda *a: [(t, e) for _, t, e, _ in oc._pasos_orden(*_orden_de(*a))][:4]   # noqa: E731
    assert estados({}, {}) == [("05 nov 2026", "ok"), ("", "no"), ("", "no"), ("", "no")]
    assert estados({"salfab": f}, {}) == [("05 nov 2026", "ok"), ("1 línea", "med"), ("", "no"), ("", "no")]
    todas = estados({"salfab": f}, {"salfab": f})
    assert todas[1][1] == "ok" and "nov" in todas[1][0], "todas salieron el mismo día: se dice la fecha"
    assert [e for _, e in estados({"salfab": f, "consol": c}, {"salfab": f})] == ["ok", "ok", "med", "no"]
    assert oc._pasos_orden(*_orden_de({}, Colocacion=None))[0][1:3] == ("", "ok"), "sin fecha no se inventa"


def test_las_ordenes_se_arman_una_vez_por_lectura_y_no_en_cada_clic(libros, monkeypatch):
    """v7.0: cada filtro o contenedor volvía a armar todas las órdenes y su HTML (~200 ms por clic)."""
    veces, original = [], oc.construir
    monkeypatch.setattr(oc, "construir", lambda *a, **k: (veces.append(1), original(*a, **k))[1])
    at = _seccion()
    primera = [m.value for m in at.markdown]
    at.text_input(key="oc_g_q").set_value("4300000455").run()
    at.text_input(key="oc_g_q").set_value("").run()
    sin_errores(at)
    assert len(veces) == 1 and [m.value for m in at.markdown] == primera
    import sheets_io as sio
    sio.invalidar_caches()                                     # guardar o ↻ Actualizar: lectura nueva
    at.run()
    assert len(veces) == 2


def test_una_pestana_de_ordenes_usa_la_lectura_vigente(libros):
    """Al filtrar corre solo la pestaña tocada: no debe quedarse con las órdenes de cuando se abrió la pantalla."""
    import streamlit as st
    viejo = oc._estado("g0")
    assert viejo["d"]
    recibido = []

    def vista(estado, usuario, rol):
        recibido.append(estado)
    st.session_state["_oc_frescas"] = {"vista"}
    oc._pestana.__wrapped__(vista, viejo, "admin")
    assert recibido[-1] is viejo, "corrida completa: no se relee"
    import sheets_io as sio
    sio.invalidar_caches()
    oc._pestana.__wrapped__(vista, viejo, "admin")
    assert recibido[-1]["datos"]["hora"] >= viejo["datos"]["hora"] and recibido[-1]["d"] is not viejo["d"]
