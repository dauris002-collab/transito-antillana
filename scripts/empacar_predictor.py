"""Convierte el HTML del predictor en el Excel que se importa al Google Sheet privado (nunca se sube al repo).

    python scripts/empacar_predictor.py predictor.html "Predictor datos.xlsx"
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__":
    from openpyxl import Workbook, load_workbook
    from predictor import a_filas, de_filas
    html = Path(sys.argv[1]).read_text(encoding="utf-8")
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Predictor"
    for i, texto in enumerate(a_filas(html), 1):
        hoja.cell(i, 1, texto).number_format = "@"
    libro.save(sys.argv[2])
    leido = [f[0] for f in load_workbook(sys.argv[2]).active.iter_rows(values_only=True)]
    assert de_filas(leido) == html
    print(f"{len(leido)} filas, {Path(sys.argv[2]).stat().st_size:,} bytes")
