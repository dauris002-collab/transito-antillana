"""Contratos del repo que ninguna prueba funcional vigila. Rápidos, sin red, sin Streamlit.

1. Todo `from <módulo propio> import X` apunta a un nombre que existe (la caída del
   17 nov: un módulo nuevo importó nombres nuevos de sheets_io y Cloud cargó el viejo).
2. Los imports a nivel de módulo no forman ciclos (los tardíos, dentro de funciones, sí valen).
3. Capas de CONTEXT.md: logica.py no usa Streamlit.
4. Toda prueba del repo está en el gate (tests/verificar.sh): una prueba que ningún
   paso corre es una prueba que no existe.
"""
import ast
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
MODULOS = {p.stem: p for p in RAIZ.glob("*.py")}


def _arbol(nombre):
    return ast.parse(MODULOS[nombre].read_text(encoding="utf-8"))


def _definidos(nombre):
    out = set()

    def visita(cuerpo):
        for s in cuerpo:
            if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(s.name)
            elif isinstance(s, ast.Assign):
                out.update(n.id for t in s.targets for n in ast.walk(t) if isinstance(n, ast.Name))
            elif isinstance(s, (ast.AnnAssign, ast.AugAssign)) and isinstance(s.target, ast.Name):
                out.add(s.target.id)
            elif isinstance(s, (ast.Import, ast.ImportFrom)):
                out.update((a.asname or a.name).split(".")[0] for a in s.names)
            elif isinstance(s, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for campo in ("body", "orelse", "finalbody"):
                    visita(getattr(s, campo, []))
                for h in getattr(s, "handlers", []):
                    visita(h.body)

    visita(_arbol(nombre).body)
    return out


def _imports_locales(nombre, solo_modulo):
    """Módulos propios que importa `nombre`. solo_modulo=True ignora los de dentro de funciones."""
    encontrados = set()

    def visita(cuerpo):
        for s in cuerpo:
            if isinstance(s, ast.ImportFrom) and s.level == 0 and s.module in MODULOS:
                encontrados.add(s.module)
            elif isinstance(s, ast.Import):
                encontrados.update(a.name for a in s.names if a.name in MODULOS)
            elif isinstance(s, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for campo in ("body", "orelse", "finalbody"):
                    visita(getattr(s, campo, []))
                for h in getattr(s, "handlers", []):
                    visita(h.body)

    if solo_modulo:
        visita(_arbol(nombre).body)
    else:
        for n in ast.walk(_arbol(nombre)):
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module in MODULOS:
                encontrados.add(n.module)
            elif isinstance(n, ast.Import):
                encontrados.update(a.name for a in n.names if a.name in MODULOS)
    return encontrados


def test_los_nombres_importados_de_modulos_propios_existen():
    faltan = []
    for m in MODULOS:
        for n in ast.walk(_arbol(m)):
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module in MODULOS:
                faltan += [f"{m}.py: from {n.module} import {a.name}" for a in n.names
                           if a.name != "*" and a.name not in _definidos(n.module)]
    assert not faltan, "Importa nombres que no existen (en Cloud: ImportError al arrancar):\n" + "\n".join(faltan)


def test_sin_ciclos_de_import_a_nivel_de_modulo():
    grafo = {m: _imports_locales(m, solo_modulo=True) for m in MODULOS}
    estado = {}

    def dfs(u, pila):
        estado[u] = 1
        for v in sorted(grafo[u]):
            if estado.get(v) == 1:
                return pila + [u, v]
            if v not in estado and (r := dfs(v, pila + [u])):
                return r
        estado[u] = 2

    for u in sorted(grafo):
        if u not in estado and (ciclo := dfs(u, [])):
            raise AssertionError("Ciclo de imports a nivel de módulo: " + " -> ".join(ciclo))


def test_logica_no_usa_streamlit():
    for n in ast.walk(_arbol("logica")):
        nombres = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                  [n.module or ""] if isinstance(n, ast.ImportFrom) else []
        assert not any(x.split(".")[0] == "streamlit" for x in nombres), "logica.py debe ser pura (CONTEXT.md, capas)"


def test_toda_prueba_esta_en_el_gate():
    gate = (RAIZ / "tests" / "verificar.sh").read_text(encoding="utf-8")
    sin_correr = [p.name for p in sorted((RAIZ / "tests").glob("test_*.py")) if p.name not in gate]
    assert not sin_correr, ("Pruebas que tests/verificar.sh no ejecuta sobre el código nuevo "
                            f"(solo correrían como 'base' en el paso 5): {sin_correr}")
    assert "tests/acceptance" in gate, "tests/verificar.sh debe correr tests/acceptance"
