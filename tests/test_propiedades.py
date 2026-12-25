"""Pruebas de propiedades: miles de entradas generadas y reglas que SIEMPRE deben
cumplirse (no ejemplos sueltos). Si una regla se rompe, Hypothesis muestra el caso mínimo."""
from datetime import date, timedelta

import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

import logica
import sheets_io as sio
from datos import libro_principal
import fake_gspread
from fake_gspread import FakeSpreadsheet

RAPIDO = settings(max_examples=400, deadline=None, suppress_health_check=list(HealthCheck))
LENTO = settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))

fechas = st.dates(min_value=date(2000, 1, 1), max_value=date(2079, 12, 31))
texto_sucio = st.one_of(
    st.text(max_size=30),
    st.sampled_from(["", " ", "nan", "None", "N/A", "-", "SI", "sí", "No", "0", "1.5", "31/02/2026", "2026-13-40",
                     "ayer", "46350", "1,200,000.50", "1.200.000,50", "RD$ 5", "=1+1", "<b>x</b>", "Aéreo", "aereo",
                     "12/11/2026", "2026-11-12", "12-nov-26", "5 de enero 2026", "Pagado", "pendiente", "ADUANAS, FLETE"]),
    fechas.map(lambda d: d.isoformat()),
    fechas.map(lambda d: d.strftime("%d/%m/%Y")),
    st.floats(allow_nan=False, allow_infinity=False, width=32).map(str),
)


# ------------------------------------------------------------------ fechas
@RAPIDO
@given(texto_sucio)
def test_parsear_fecha_nunca_falla(v):
    r = sio.parsear_fecha(v)
    assert r is None or isinstance(r, date)
    assert isinstance(sio.formato_eta(v), str)
    assert logica.analizar_eta(v)["tipo"] in {"vacia", "iso", "ambigua", "convertible", "ilegible"}


@RAPIDO
@given(fechas)
def test_fecha_iso_va_y_vuelve(d):
    assert sio.parsear_fecha(d.isoformat()) == d
    assert sio.parsear_fecha(d.isoformat() + " 00:00:00") == d
    assert sio.parsear_fecha(d.strftime("%Y%m%d")) == d
    assert sio.parsear_fecha((d - sio.EPOCH_SHEETS).days) == d
    assert sio.parsear_fecha(sio.formato_eta(d)) == d, "lo que la app muestra, la app lo vuelve a leer igual"


@RAPIDO
@given(fechas)
def test_fecha_dia_mes_anio_se_lee_como_dia_primero(d):
    assert sio.parsear_fecha(d.strftime("%d/%m/%Y")) == d
    assert sio.parsear_fecha(f"{d.day} de {sio.MESES_ES[d.month].lower()} de {d.year}") == d
    assert sio.parsear_fecha(f"{d.day:02d}-{sio.MESES_ES_CORTO[d.month]}-{d.year % 100:02d}") == d


# ------------------------------------------------------------------- montos
@RAPIDO
@given(texto_sucio)
def test_a_numero_nunca_falla(v):
    r = sio.a_numero(v)
    assert r is None or (isinstance(r, float) and r == r)


@RAPIDO
@given(st.integers(min_value=0, max_value=10**11).map(lambda n: n / 100))
def test_monto_formateado_va_y_vuelve(x):
    for texto in (f"{x:,.2f}", f"{x:.2f}", f"RD$ {x:,.2f}", f"US$ {x:,.2f}",
                  f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")):   # 1.234.567,89
        assert sio.a_numero(texto) == pytest.approx(x), texto


@RAPIDO
@given(st.integers(min_value=1_000_000, max_value=10**12))
def test_miles_con_puntos_no_se_pierden(n):
    assert sio.a_numero(f"{n:,}".replace(",", ".")) == float(n)     # 1.200.000
    assert sio.a_numero(f"{n:,}") == float(n)                        # 1,200,000


@RAPIDO
@given(st.one_of(st.none(), st.booleans(), st.integers(-5, 10**17), st.floats(), st.text(max_size=5)))
def test_prioridad_valida(n):
    ok = sio.es_prioridad_valida(n)
    if ok:
        assert not isinstance(n, bool) and float(n) == int(float(n)) and 1 <= int(float(n)) <= sio.PRIORIDAD_MAX


# ------------------------------------------------------------- estado/flujo
@RAPIDO
@given(st.one_of(st.none(), fechas, texto_sucio), st.sampled_from(["", "SI", "si", "Sí", "NO", "no", "x", None]), fechas)
def test_estado_embarque(eta, llego, hoy):
    estado, dias = logica.estado_embarque(eta, llego, hoy)
    assert estado in logica.PRIORIDAD_ESTADO
    f = sio.parsear_fecha(eta)
    if f is None:
        assert estado == logica.EST_SIN_FECHA
    elif sio.es_llego_si(llego):
        assert estado == logica.EST_PUERTO and dias >= 0, "confirmado = en puerto, nunca 'retrasado' ni 'en tránsito'"
    elif estado == logica.EST_RETRASADO:
        assert sio.es_llego_no(llego) and f < hoy
    assert isinstance(logica.texto_estado(estado, dias, "Aéreo"), str)


@RAPIDO
@given(st.one_of(st.none(), fechas), st.one_of(st.none(), fechas), st.one_of(st.none(), fechas))
def test_orden_del_flujo(llegada, decl, alm):
    msg = sio._validar_orden_flujo(llegada, decl, alm)
    presentes = [f for f in (llegada, decl, alm) if f]
    assert (msg == "") == (presentes == sorted(presentes))


@RAPIDO
@given(st.one_of(st.none(), fechas, texto_sucio), st.one_of(st.none(), fechas))
def test_eta_confirmado_valido_implica_no_futuro(eta, decl):
    if sio.validar_eta_confirmado(eta, decl) == "":
        f = sio.parsear_fecha(eta)
        assert f is not None and f <= sio.hoy_rd() and (decl is None or f <= decl)


fila_transito = st.fixed_dictionaries({
    sio.COL_BL: st.one_of(st.sampled_from(["A1", "a1", "B2", ""]), st.text(max_size=8)),
    sio.COL_DESC: texto_sucio, sio.COL_CANT: texto_sucio, sio.COL_PAIS: texto_sucio,
    sio.COL_ETA: texto_sucio, sio.COL_LLEGO: st.sampled_from(["", "SI", "Sí", "NO", "tal vez"]),
    sio.COL_FECHA_DECLARACION: texto_sucio, sio.COL_VIA: st.sampled_from(["", "Aéreo", "AEREO", "Marítimo", "x"]),
    sio.COL_FECHA_SALIDA: texto_sucio, sio.COL_EMPRESA_EMBARQUE: texto_sucio,
    "Categoria": st.sampled_from(sio.CATEGORIAS), "FilaSheet": st.integers(2, 500),
})


@LENTO
@given(st.lists(fila_transito, max_size=12))
def test_enriquecer_aguanta_datos_sucios(filas):
    df = pd.DataFrame(filas, columns=list(fila_transito.wrapped_strategy.mapping) if hasattr(fila_transito, "wrapped_strategy") else None) \
        if filas else pd.DataFrame(columns=[sio.COL_BL, sio.COL_DESC, sio.COL_CANT, sio.COL_PAIS, sio.COL_ETA])
    for c in sio.ALL_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    out = logica.enriquecer(df)
    assert len(out) == len(df)
    for _, r in out.iterrows():
        confirmado = sio.es_llego_si(r[sio.COL_LLEGO])
        assert (r["F_Puerto"] is not None and not pd.isna(r["F_Puerto"])) <= confirmado, \
            "sin '¿Llegó?' = SI no hay fecha de llegada"
        if not confirmado:
            assert r["DiasEnPuerto"] is None or pd.isna(r["DiasEnPuerto"]), "el reloj de puerto no corre sin confirmar"
        assert r["EstadoTexto"] in logica.PRIORIDAD_ESTADO
        assert r["EmpresaTransito"]


# -------------------------------------------------------------------- pagos
fila_pago = st.fixed_dictionaries({
    **{c: st.one_of(st.just(""), texto_sucio, st.integers(0, 10**7).map(str)) for c in sio.CONCEPTOS_PAGO},
    sio.COL_BL: st.sampled_from(["A1", "a1 ", "B2", "ZZ", ""]), sio.COL_DESC: texto_sucio,
    sio.COL_EMPRESA: st.sampled_from(["", "tecnicaribe", "Motor Ibérico", "Otra"]),
    sio.COL_ESTADO_PAGO: st.sampled_from(["", "Pagado", "pagado", "Pendiente", "x"]),
    sio.COL_FECHA_SIN_MORA: texto_sucio, sio.COL_FECHA_PAGO_REAL: texto_sucio,
    sio.COL_PAGOREAL_USD: texto_sucio, sio.COL_PAGOREAL_DOP: texto_sucio,
    sio.COL_CONCEPTOS_PAGADOS: st.one_of(texto_sucio, st.lists(st.sampled_from(sio.CONCEPTOS_PAGO + ["ADUANA"]),
                                                               max_size=5).map(", ".join)),
    sio.COL_PRIORIDAD: texto_sucio, sio.COL_PAGO_LLEGADA: texto_sucio,
})


@LENTO
@given(st.lists(fila_pago, max_size=10), st.lists(fila_transito, max_size=6))
def test_enriquecer_pagos_aguanta_datos_sucios(pagos, transito):
    dfp = pd.DataFrame(pagos)
    for c in sio.COLUMNAS_PAGOS:
        if c not in dfp.columns:
            dfp[c] = ""
    act = pd.DataFrame(transito)
    for c in sio.ALL_COLUMNS + ["Categoria", "FilaSheet"]:
        if c not in act.columns:
            act[c] = ""
    hist = pd.DataFrame(columns=sio.COLUMNAS_RECIBIDO)
    out = logica.enriquecer_pagos(dfp, act, hist)
    assert len(out) == len(dfp)
    for _, r in out.iterrows():
        assert r["EstadoEfectivo"] in ("Pagado", "Pendiente")
        if r["FechaPagoRealParsed"] is not None and not pd.isna(r["FechaPagoRealParsed"]):
            assert r["EstadoEfectivo"] == "Pagado", "con fecha de pago real siempre es Pagado (decisión 9)"
        assert set(r["ConceptosPagados"]) <= set(sio.CONCEPTOS_PAGO)
        ta, tp = r["TotalActual"], r["TotalPendiente"]
        assert (ta is None) == (tp is None)
        if ta is not None and not r["ConceptosPagados"]:
            assert ta == tp, "sin cotejo, lo pendiente es el total"
    res = logica.resumen_pagos(out[out["TieneMontos"]])
    assert res["n_pagados"] + res["n_abiertos"] == int(out["TieneMontos"].sum())
    assert res["dias_pago_promedio"] is None or res["dias_pago_promedio"] >= 0, "decisión 32: nunca negativo"
    assert res["sobrecosto"]["USD"] >= 0 and res["sobrecosto"]["DOP"] >= 0
    logica.llegadas_desfasadas(dfp, act, hist)
    logica.pagos_sin_empresa(dfp, act, hist)


@RAPIDO
@given(st.dictionaries(st.sampled_from(sio.CONCEPTOS_PAGO), st.integers(0, 10**9), max_size=13),
       st.sets(st.sampled_from(sio.CONCEPTOS_PAGO)))
def test_cotejo_nunca_aumenta_lo_pendiente(montos, cotejados):
    fila = {c: str(v) for c, v in montos.items()}
    fila[sio.COL_CONCEPTOS_PAGADOS] = "; ".join(cotejados)
    total = logica.totales_conceptos(fila)
    pend = logica.totales_conceptos(fila, excluir=set(logica.conceptos_cotejados(fila)[0]))
    if total is None:
        assert pend is None
        return
    for m in ("USD", "DOP"):
        assert 0 <= pend[m] <= total[m]
        esperado = sum(v for c, v in montos.items() if sio.MONEDA_CONCEPTO[c] == m and c not in cotejados)
        assert pend[m] == pytest.approx(esperado), "USD y DOP nunca se mezclan"


@RAPIDO
@given(st.lists(st.tuples(st.one_of(st.none(), st.integers(1, 50)), st.one_of(st.none(), st.integers(-5, 400))), max_size=15))
def test_orden_de_pago_prioridad_siempre_manda(items):
    import pagos
    orden = sorted(items, key=lambda t: pagos._clave_antiguedad(t[0], t[1], None))
    prios = [p for p, _ in orden]
    con = [p for p in prios if p is not None]
    assert prios == con + [None] * (len(prios) - len(con)), "sin prioridad siempre debajo (decisión 11)"
    assert con == sorted(con)


# -------------------------------- escrituras: reintentar nunca duplica ni pisa
def _libro():
    import streamlit
    streamlit.cache_data.clear()
    streamlit.cache_resource.clear()
    libro = libro_principal()
    sio.get_spreadsheet = lambda: libro
    return libro


def _bls(hoja):
    c = hoja.columna("BL")
    return [sio._norm(hoja.real(r, c)) for r in range(2, 400) if hoja.real(r, c) != ""]


@LENTO
@given(st.integers(1, 4), st.data())
def test_sincronizar_pagos_es_idempotente(veces, data):
    libro = _libro()
    datos = sio.cargar_todo()
    for _ in range(veces):
        ok, _msg = sio.sincronizar_pagos_con_transito(datos["activos"], datos["historico"])
        assert ok
    bls = _bls(libro.hoja("Pagos"))
    assert len(bls) == len(set(bls)), "un BL nunca queda dos veces en Pagos"


ACCIONES = st.sampled_from(["si", "no", "declarar", "quitar_decl", "editar", "archivar", "eliminar"])


@LENTO
@given(st.lists(st.tuples(ACCIONES, st.integers(0, 30), st.integers(-10, 10), st.booleans()), min_size=1, max_size=8))
def test_una_escritura_solo_toca_su_fila(pasos):
    """Cualquier secuencia de acciones sobre una fila al azar: las DEMÁS filas de la
    pestaña quedan idénticas, ningún embarque se duplica ni desaparece sin archivarse."""
    libro = _libro()
    for accion, cual, delta, repetir in pasos:
        sio.invalidar_caches()
        activos = sio.cargar_todo()["activos"]
        if activos.empty:
            break
        fila = activos.iloc[cual % len(activos)]
        cat, bl, n = fila["Categoria"], fila[sio.COL_BL], int(fila["FilaSheet"])
        hoja = libro.hoja(cat)
        ajenas = {k: v for k, v in hoja.celdas.items() if k[0] != n}
        total_antes = sum(len(_bls(libro.hoja(c))) for c in sio.CATEGORIAS) + len(_bls(libro.hoja("Recibido (Mes)")))
        fecha = sio.hoy_rd() + timedelta(days=delta)
        sello = fila[sio.COL_ACTUALIZACION]

        def ejecutar():
            if accion == "si":
                return sio.confirmar_llegada(bl, cat, fila_sugerida=n, sello_esperado=sello)
            if accion == "no":
                return sio.marcar_no_llego(bl, cat, fila_sugerida=n, sello_esperado=sello)
            if accion == "declarar":
                return sio.fijar_fecha_declaracion(bl, cat, fecha=fecha, fila_sugerida=n, sobrescribir=True)
            if accion == "quitar_decl":
                return sio.avanzar_estado_puerto(bl, cat, sio.ETAPA_LLEGADA, fila_sugerida=n)
            if accion == "editar":
                return sio.actualizar_embarque(bl, cat, {sio.COL_CANT: str(delta), sio.COL_ETA: fecha.isoformat()},
                                               fila_sugerida=n, sello_esperado=sello)
            if accion == "archivar":
                return sio.marcar_como_recibido(bl, cat, fila_sugerida=n, fecha_almacen=fecha)
            return sio.eliminar_embarque(bl, cat, fila_sugerida=n)

        ok, _msg = ejecutar()
        if repetir:
            ejecutar()          # doble clic / reintento: no debe duplicar ni romper nada
        salio = ok and accion in ("archivar", "eliminar")
        if salio:
            # la fila se fue: las de abajo suben una posición, con el mismo contenido
            esperado = {((r - 1 if r > n else r), c): v for (r, c), v in ajenas.items()}
            if not repetir:
                assert dict(hoja.celdas) == esperado
        else:
            assert {k: v for k, v in hoja.celdas.items() if k[0] != n} == ajenas, f"{accion} tocó otra fila"
        total = sum(len(_bls(libro.hoja(c))) for c in sio.CATEGORIAS) + len(_bls(libro.hoja("Recibido (Mes)")))
        if not repetir:
            assert total == total_antes - (1 if (ok and accion == "eliminar") else 0), \
                "archivar mueve, no duplica ni pierde"
        # Invariantes del Sheet tras cualquier acción aceptada
        for c in sio.CATEGORIAS:
            h = libro.hoja(c)
            for r in range(2, 60):
                if h.real(r, 1) == "":
                    continue
                llego, decl = h.valor(r, "¿Llegó? SI/NO"), sio.parsear_fecha(h.valor(r, "Fecha_Declaracion"))
                eta = sio.parsear_fecha(h.valor(r, "Llegada a Puerto (ETA)"))
                if ok and (c, r) == (cat, n) and not salio:
                    if sio.es_llego_si(llego):
                        assert eta is not None and eta <= sio.hoy_rd(), "confirmado con ETA futuro o ilegible"
                        assert decl is None or (eta <= decl <= sio.hoy_rd()), "declaración fuera de orden o futura"
                    else:
                        assert decl is None or accion == "editar", "declaración sin llegada confirmada"


@LENTO
@given(st.sampled_from(["MON-DECL", "ELE-1"]), st.integers(1, 3), st.sampled_from([403, 500]))
def test_archivar_con_fallo_a_medias_no_duplica_al_reintentar(bl, intentos, codigo):
    """Archivar son dos escrituras. Si la segunda (borrar del origen) falla, repetir
    la acción no puede dejar el embarque dos veces en el histórico."""
    libro = _libro()
    cat = "Montacargas" if bl.startswith("MON") else "Elevadores"
    rec = libro.hoja("Recibido (Mes)")
    n_fallos = 1 if codigo == 403 else sio.REINTENTOS_API
    libro.fallar_en = {libro._ops + 2 + i: codigo for i in range(n_fallos)}   # 1ª op = append; 2ª = borrar
    ok, msg = sio.marcar_como_recibido(bl, cat, fecha_almacen=sio.hoy_rd())
    assert not ok and "No cambió nada" in msg
    assert _bls(rec).count(sio._norm(bl)) == 0 and _bls(libro.hoja(cat)).count(sio._norm(bl)) == 1
    for _ in range(intentos):
        sio.marcar_como_recibido(bl, cat, fecha_almacen=sio.hoy_rd())
    assert _bls(rec).count(sio._norm(bl)) == 1
    assert _bls(libro.hoja(cat)).count(sio._norm(bl)) == 0


def test_archivar_si_tampoco_se_puede_deshacer_avisa_que_no_se_repita():
    libro = _libro()
    libro.fallar_en = {libro._ops + 2 + i: 403 for i in range(3)}    # falla borrar el origen Y deshacer la copia
    ok, msg = sio.marcar_como_recibido("MON-DECL", "Montacargas", fecha_almacen=sio.hoy_rd())
    assert not ok and "NO repitas la acción" in msg


def test_archivar_no_deshace_la_copia_si_el_borrado_si_se_aplico():
    """Google devuelve error al borrar el origen pero el borrado SÍ ocurrió: la copia del
    archivo no se toca (deshacerla dejaría el embarque fuera de las dos pestañas)."""
    libro = _libro()
    m, rec = libro.hoja("Montacargas"), libro.hoja("Recibido (Mes)")
    original = m.delete_rows

    def borra_y_falla(fila):
        original(fila)
        raise fake_gspread.api_error(403)
    m.delete_rows = borra_y_falla
    ok, msg = sio.marcar_como_recibido("MON-DECL", "Montacargas", fecha_almacen=sio.hoy_rd())
    assert not ok and "NO repitas la acción" in msg
    assert _bls(rec).count("mon-decl") == 1 and _bls(m).count("mon-decl") == 0


@LENTO
@given(st.integers(1, 3))
def test_guardar_pago_repetido_no_crea_filas(veces):
    libro = _libro()
    p = libro.hoja("Pagos")
    antes = len(_bls(p))
    for _ in range(veces):
        assert sio.guardar_pago("BL-NUEVO-X", {"ADUANAS": 100.0, "FLETE": ""}, empresa="Tecnicaribe")[0]
        assert sio.guardar_pago("bl-nuevo-x ", {"ADUANAS": 250.0})[0]     # mismo BL con otra grafía
    assert len(_bls(p)) == antes + 1
    f = _bls(p).index("bl-nuevo-x") + 2
    assert p.valor(f, "ADUANAS") == 250.0 and p.valor(f, "Empresa") == "Tecnicaribe"


@RAPIDO
@given(st.lists(st.sampled_from(["A", "a", "B", "b ", "C", ""]), min_size=1, max_size=8), st.sampled_from(["A", "B", "C", "Z"]),
       st.one_of(st.none(), st.integers(1, 10)))
def test_localizar_fila_nunca_devuelve_otro_bl(bls, objetivo, sugerida):
    import streamlit
    streamlit.cache_data.clear()
    streamlit.cache_resource.clear()
    libro = FakeSpreadsheet({"General": [["BL", "Descripcion"]] + [[b, "x"] for b in bls]})
    sio.get_spreadsheet = lambda: libro
    fila, error = sio._localizar_fila(sio.get_worksheet("General"), objetivo, sugerida)
    coincidencias = [i + 2 for i, b in enumerate(bls) if sio._norm(b) == sio._norm(objetivo)]
    if fila is not None:
        assert fila in coincidencias and error == ""
        assert len(coincidencias) == 1 or fila == sugerida, "con BL repetido solo vale la fila que la pantalla mostró"
    else:
        assert error and (not coincidencias or len(coincidencias) > 1)


# ------------------------------------------- v5.63: escrituras seguras y lectura parcial
def _aplica_y_falla(hoja, metodo, error, veces=1):
    """Google aplica la operación pero la respuesta es un error (5xx o corte de red)."""
    original, n = getattr(hoja, metodo), [0]

    def f(*a, **k):
        r = original(*a, **k)
        n[0] += 1
        if n[0] <= veces:
            raise error
        return r
    setattr(hoja, metodo, f)


def _errores_ambiguos():
    import requests
    return [fake_gspread.api_error(503), fake_gspread.api_error(500), requests.exceptions.ReadTimeout("falso")]


@pytest.mark.parametrize("i", range(3))
@pytest.mark.parametrize("accion", ["eliminar", "archivar"])
def test_un_borrado_ya_aplicado_no_se_lleva_otro_embarque(accion, i):
    # v5.62: el reintento borraba la fila que había subido a ese número, y devolvía «todo bien».
    libro = _libro()
    m = libro.hoja("Montacargas")
    antes = _bls(m)
    _aplica_y_falla(m, "delete_rows", _errores_ambiguos()[i])
    bl, fila = ("MON-TRANSITO", 2) if accion == "eliminar" else ("MON-DECL", 7)
    ok, msg = (sio.eliminar_embarque(bl, "Montacargas", fila_sugerida=fila) if accion == "eliminar" else
               sio.marcar_como_recibido(bl, "Montacargas", fila_sugerida=fila, fecha_almacen=sio.hoy_rd()))
    assert ok, msg
    antes.remove(bl.lower())
    assert _bls(m) == antes


@pytest.mark.parametrize("i", range(3))
def test_un_alta_ya_aplicada_no_se_duplica(i):
    libro = _libro()
    _aplica_y_falla(libro.hoja("General"), "append_row", _errores_ambiguos()[i])
    assert sio.append_row({"BL": "NUEVO-1", "Descripcion": "x", sio.COL_ETA: "2026-12-30"}, "General")[0]
    assert _bls(libro.hoja("General")).count("nuevo-1") == 1
    rec = libro.hoja("Recibido (Mes)")
    _aplica_y_falla(rec, "append_row", _errores_ambiguos()[i])
    assert sio.marcar_como_recibido("MON-DECL", "Montacargas", fila_sugerida=7, fecha_almacen=sio.hoy_rd())[0]
    assert _bls(rec).count("mon-decl") == 1


def test_dos_personas_borrando_a_la_vez_no_se_llevan_otra_fila():
    import threading
    import time
    libro = _libro()
    m = libro.hoja("Montacargas")
    antes, borrar = _bls(m), m.delete_rows

    def lento(fila, *a):
        time.sleep(0.05 if fila == 2 else 0.3)          # la de arriba se borra primero y corre las demás
        return borrar(fila, *a)
    m.delete_rows = lento
    hilos = [threading.Thread(target=sio.eliminar_embarque, args=(b, "Montacargas", f))
             for b, f in (("MON-NOLLEGO", 5), ("MON-TRANSITO", 2))]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert sorted(set(antes) - set(_bls(m))) == ["mon-nollego", "mon-transito"]


def test_una_lectura_que_se_cruza_con_un_guardado_no_deja_el_dato_viejo():
    import threading
    libro = _libro()
    original, empezo, sigue, n = libro.values_batch_get, threading.Event(), threading.Event(), [0]

    def lenta(rangos, params=None):
        r = original(rangos, params)
        n[0] += 1
        if n[0] == 1:
            empezo.set()
            sigue.wait(5)
        return r
    libro.values_batch_get = lenta
    a = threading.Thread(target=sio.cargar_todo)
    a.start()
    empezo.wait(5)
    assert sio.actualizar_embarque("GEN-1", "Generadores", {"Cantidad": "99"}, fila_sugerida=2, forzar=True)[0]
    sio.invalidar_caches()
    sigue.set()
    a.join()
    d = sio.cargar_todo()["activos"]
    assert d.loc[d["BL"] == "GEN-1", "Cantidad"].iloc[0] == "99"


def test_archivar_o_eliminar_con_pantalla_vieja_se_rechaza():
    libro = _libro()
    foto = dict(libro.hoja("Montacargas").celdas)
    for r in (sio.marcar_como_recibido("MON-DECL", "Montacargas", 7, fecha_almacen=sio.hoy_rd(), sello_esperado="viejo"),
              sio.eliminar_embarque("MON-DECL", "Montacargas", 7, sello_esperado="viejo"),
              sio.quitar_de_recibido("HIS-1", fila_sugerida=2, sello_esperado="viejo")):
        assert not r[0] and "modificó este" in r[1]
    assert dict(libro.hoja("Montacargas").celdas) == foto


@LENTO
@given(st.lists(st.tuples(ACCIONES, st.integers(0, 30), st.integers(-10, 0)), min_size=1, max_size=6))
def test_la_lectura_parcial_da_lo_mismo_que_la_completa(pasos):
    """Tras cualquier secuencia de guardados, releer solo las pestañas escritas deja los mismos datos que
    releer el libro entero."""
    _libro()
    for accion, cual, delta in pasos:
        activos = sio.cargar_todo()["activos"]
        if activos.empty:
            break
        f = activos.iloc[cual % len(activos)]
        cat, bl, n, fecha = f["Categoria"], f[sio.COL_BL], int(f["FilaSheet"]), sio.hoy_rd() + timedelta(days=delta)
        {"si": lambda: sio.confirmar_llegada(bl, cat, n), "no": lambda: sio.marcar_no_llego(bl, cat, n),
         "declarar": lambda: sio.fijar_fecha_declaracion(bl, cat, fecha=fecha, fila_sugerida=n, sobrescribir=True),
         "quitar_decl": lambda: sio.avanzar_estado_puerto(bl, cat, sio.ETAPA_LLEGADA, fila_sugerida=n),
         "editar": lambda: sio.actualizar_embarque(bl, cat, {sio.COL_CANT: str(delta)}, fila_sugerida=n, forzar=True),
         "archivar": lambda: sio.marcar_como_recibido(bl, cat, n, fecha_almacen=fecha),
         "eliminar": lambda: sio.eliminar_embarque(bl, cat, n)}[accion]()
        sio.invalidar_caches()
        parcial = sio.cargar_todo()
        sio.invalidar_caches()                  # sin haber guardado: relee todo
        completa = sio.cargar_todo()
        for k in ("activos", "historico", "pagos"):
            pd.testing.assert_frame_equal(parcial[k], completa[k])


def test_tras_guardar_solo_se_relee_la_pestana_escrita():
    libro = _libro()
    sio.cargar_todo()
    pedidos, original = [], libro.values_batch_get
    libro.values_batch_get = lambda r, params=None: (pedidos.append(r), original(r, params))[1]
    assert sio.actualizar_embarque("GEN-1", "Generadores", {"Cantidad": "7"}, fila_sugerida=2, forzar=True)[0]
    sio.invalidar_caches()
    sio.cargar_todo()
    assert len(pedidos) == 1 and len(pedidos[0]) == 1 and "Generadores" in pedidos[0][0]
    sio.invalidar_caches()                      # ↻ Actualizar: el libro entero
    sio.cargar_todo()
    assert len(pedidos[1]) == 11


@pytest.mark.parametrize("texto", ["25/8/2026 0:00:00", "25/08/2026 14:30", "25 ago 2026, 2:30 p. m.", "2026-08-25T14:30:00"])
def test_fecha_con_hora_se_lee(texto):
    # Sheets muestra así una celda de fecha y hora; v5.62 la daba por ilegible.
    from datetime import date
    assert sio.parsear_fecha(texto) == date(2026, 8, 25)


def test_las_conexiones_a_google_tienen_tope_de_espera(monkeypatch):
    # Sin tope, una conexión sin respuesta dejaba la lectura colgada para todos.
    import importlib.util
    import pathlib
    import types
    # Copia propia del módulo: otras pruebas del mismo proceso reemplazan get_spreadsheet_ordenes por un falso.
    ruta = pathlib.Path(sio.__file__).with_name("ordenes.py")
    spec = importlib.util.spec_from_file_location("ordenes_original", ruta)
    ordenes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ordenes)
    vistos = []

    class Cliente:
        def set_timeout(self, t):
            vistos.append(t)

        def open_by_key(self, _):
            assert vistos, "el tope se pone antes de abrir"
            return self
    monkeypatch.setattr(ordenes.gspread, "authorize", lambda c: Cliente())
    monkeypatch.setattr(ordenes, "Credentials", types.SimpleNamespace(from_service_account_info=lambda *a, **k: None))
    monkeypatch.setattr(ordenes.st, "secrets", {"gcp_service_account": {}, "ORDENES_SHEET_ID": "x"})
    ordenes.get_spreadsheet_ordenes.clear()
    ordenes.get_spreadsheet_ordenes()
    ordenes.get_spreadsheet_ordenes.clear()
    assert vistos == [sio.ESPERA_GOOGLE]
    fuente = pathlib.Path(sio.__file__).read_text(encoding="utf-8")
    assert fuente.count("client.set_timeout(ESPERA_GOOGLE)") == fuente.count("gspread.authorize(") == 2


# ---------------------------------------------------------------- analítica
@LENTO
@given(st.lists(fila_transito, max_size=12), st.integers(0, 40))
def test_llegadas_mensuales_no_pierde_ni_inventa(transito, n_hist):
    """Cada embarque con fecha legible aparece UNA vez; lo no confirmado nunca cae en
    un mes pasado; el histórico siempre cuenta como llegada confirmada."""
    import analitica as an
    import streamlit
    from datos import libro_analitica
    streamlit.cache_data.clear()
    libro = libro_analitica()
    sio.get_spreadsheet = lambda: libro
    historico = sio.cargar_todo()["historico"].head(n_hist)
    act = pd.DataFrame(transito)
    for c in sio.ALL_COLUMNS + ["Categoria", "FilaSheet"]:
        if c not in act.columns:
            act[c] = ""
    out = an._llegadas_mensuales(act, historico)
    con_fecha_act = sum(1 for v in act[sio.COL_ETA] if sio.parsear_fecha(v))
    con_fecha_hist = sum(1 for _, r in historico.iterrows()
                         if sio.parsear_fecha(r.get(sio.COL_FECHA_LLEGADA_PUERTO, "")) or sio.parsear_fecha(r.get(sio.COL_ETA, "")))
    assert len(out) == con_fecha_act + con_fecha_hist
    mes_actual = date(sio.hoy_rd().year, sio.hoy_rd().month, 1)
    prog = out[out["Estado"] == an.LLEGADA_PROGRAMADA]
    assert all(m >= mes_actual for m in prog["Mes"])
    assert len(prog) == sum(1 for v, ll in zip(act[sio.COL_ETA], act[sio.COL_LLEGO])
                            if sio.parsear_fecha(v) and not sio.es_llego_si(ll))
    assert set(out["Via"]) <= {sio.VIA_AEREA, sio.VIA_MARITIMA}
    an._figura_llegadas_mes(out)
    an._figura_llegadas_via_mes(out)


_FECHAS = st.one_of(st.just(""), st.integers(0, 400).map(lambda n: (sio.hoy_rd() - timedelta(days=n)).isoformat()), st.just("no es fecha"))


@LENTO
@given(st.lists(st.tuples(_FECHAS, _FECHAS, _FECHAS, _FECHAS, _FECHAS, _FECHAS, st.sampled_from(["Aéreos", "General", "Generadores"]),
                          st.sampled_from(["REPUESTOS PARA GENERADORES", "GENERADOR 80KW", "", "HV607", "SILLÓN"])), max_size=15))
def test_analitica_los_tramos_suman_el_total(filas):
    """Ningún recibido se pierde ni se inventa; los tramos de cada embarque suman sus días en puerto, y sin fecha de
    almacén real no hay días (DECISIONS #12)."""
    import analitica as an
    import streamlit
    streamlit.cache_data.clear()
    historico = pd.DataFrame([{**dict.fromkeys(sio.COLUMNAS_RECIBIDO, ""), "BL": f"P-{i}", "Descripcion": desc, "Pais_Origen": "USA",
                               "Fecha_Recibido": rec, "Fecha_Salida": sal, "Fecha_Llegada_Puerto": lle, "Fecha_Declaracion": dec,
                               "Fecha_Almacen": alm, "Categoria_Origen": cat}
                              for i, (rec, sal, lle, dec, alm, _, cat, desc) in enumerate(filas)], columns=sio.COLUMNAS_RECIBIDO)
    pagos = pd.DataFrame([{"BL": f" p-{i} ", "Empresa": "TECNICARIBE", "Fecha_PagoRealizado": f[5]} for i, f in enumerate(filas)],
                         columns=["BL", "Empresa", "Fecha_PagoRealizado"])
    df = an._recibidos(historico, pagos)
    assert len(df) == sum(1 for f in filas if sio.parsear_fecha(f[0]))
    for r in df.to_dict("records"):
        real = filas[int(r["BL"][2:])]
        lle, dec, alm, pago = (sio.parsear_fecha(v) for v in real[2:6])
        en_orden = bool(lle and dec and alm and lle <= dec <= alm)
        assert pd.notna(r["total"]) == en_orden
        if en_orden:
            assert r["total"] == (alm - lle).days == r["declarar"] + r["resto"]
            assert pd.notna(r["pago"]) == bool(pago and dec <= pago <= alm)
            if pd.notna(r["pago"]):
                assert r["pago"] + r["retiro"] == r["resto"] and min(r["pago"], r["retiro"]) >= 0
        assert r["Empresa"] == "Tecnicaribe", "sin empresa en Tránsito manda la de Pagos"
    corte = an._tramos(df)
    if corte:
        base = df[df["pago"].notna()] if corte[2] else df[df["total"].notna()]
        assert corte[1] == len(base) and abs(sum(d for _, d in corte[0]) - base["total"].mean()) < 1e-9
        an._html_contenedor(an._promedio_n(df["total"])[0], [], corte[0])
    for columna in ("Pais", "Mercancia"):
        for elegido in (None, "USA", "Repuestos", "Camiones"):
            partes, demas = an._reparto(df, columna, 2, elegido)
            assert sum(n for _, n in partes) + demas == len(df) and len(partes) <= 2
            assert elegido not in set(df[columna]) or elegido in dict(partes), "el elegido siempre se ve"
            colores = an._colores([n for n, _ in partes], df, columna, an.PALETA_MERCANCIA)
            assert len(set(colores.values())) == len(partes), "dos partes nunca comparten color"


@pytest.mark.parametrize("categoria,descripcion,familia", [
    ("Aéreos", "REPUESTO PARA CAMIONES", "Repuestos"), ("Carga Suelta", "REPUSTOS CAMIONES", "Repuestos"),
    ("Generadores", "GENERADOR 600KW", "Generadores"), ("Generadores", "", "Generadores"),
    ("Generadores", "REPUESTOS PARA GENERADORES", "Repuestos"), ("General", "TORRES GENERADORAS", "Generadores"),
    ("General", "HV607 4X2", "Camiones"), ("General", "Grúa", "Construcción y Minería"), ("Equipos", "CAMION GRUA", "Camiones"),
    ("Equipos", "ASCENSORES", "Elevadores"), ("Carga Suelta", "ACEITES LUBRICANTES", "Lubricantes"), ("Aéreos", "CNH", "Repuestos"),
    ("Carga Suelta", "SILENCIADORES MONTACARGAS", "Repuestos"), ("Consolidados", "CONSOLIDADO #7", "Consolidados"),
    ("Carga Suelta", "SILLÓN", "Otros"), ("Aéreos", "", "Otros"), ("Aéreos", None, "Otros"),
])
def test_mercancia_sale_de_la_descripcion_y_no_del_modo_de_transporte(categoria, descripcion, familia):
    import analitica as an
    assert an._mercancia(categoria, descripcion) == familia


def test_periodos_cubren_el_cambio_de_anio_y_lo_mas_viejo():
    import analitica as an
    meses = [date(2025, 7, 1), date(2026, 7, 1), date(2026, 12, 1)]
    p = an._periodos(meses, date(2027, 1, 3))
    assert p[an.DOCE][:2] == (date(2026, 2, 1), date(2027, 1, 1)) and p[an.TRES][:2] == (date(2026, 11, 1), date(2027, 1, 1))
    assert p[an.TODO][:2] == (date(2025, 7, 1), date(2027, 1, 1)) and p["2026"][:2] == (date(2026, 1, 1), date(2026, 12, 1))
    assert "Diciembre 2026" in p and an.TODO not in an._periodos([date(2026, 12, 1)], date(2026, 12, 24))
