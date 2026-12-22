# transito-antillana

App Streamlit + Google Sheets (gspread), desplegada en Streamlit Community Cloud desde `main`. `main` es producción. Responde en español, directo.

Antes de diagnosticar lee CONTEXT.md (arquitectura, hojas, despliegue). DECISIONS.md tiene 476 líneas: no lo cargues entero, busca lo que toques con `grep -n "^## " DECISIONS.md`. Lo que contradiga DECISIONS.md es una decisión, no un bug. Si CONTEXT.md y el código discrepan, manda el código.

## Verificar (sin red ni credenciales; el Sheet es un falso en memoria)

- `bash scripts/check.sh`: ~20 s. Corre tras cada cambio. Compila, contratos de imports, propiedades y diferencial contra `origin/main`.
- `bash scripts/check.sh --full`: lo mismo que CI, ~3,5 min. Corre antes de entregar si el cambio toca escrituras al Sheet, pagos, fechas, acceso o reglas de negocio. En la duda, corre esta.
- Cambio solo visual: basta `check.sh`, más capturas de escritorio y celular (`tests/navegador.py`). La completa corre en el CI del PR, y ningún cambio entra a `main` antes de que termine.
- Un fallo corregido lleva una prueba que falla antes del cambio y pasa después.
- Primera vez: `python3 -m venv .venv && . .venv/bin/activate && pip install -r tests/requirements-dev.txt`.

## Por qué existen estas reglas

- Estabilidad: un push a `main` cambia lo que ve la empresa. Sin problema real o pedido explícito, no toques lo que funciona, y sin refactors ni renombres.
- Las pruebas son el árbitro. No las aflojes para que pasen; tras 3 intentos fallidos, detente y reporta qué probaste.
- Un cambio de comportamiento a propósito se declara en `CAMBIOS_ESPERADOS` (tests/test_diferencial.py). Esa decisión es del dueño: pídela, no la tomes.
- Bloqueados por permisos y vigilados por CI (los decide una persona): `tests/acceptance/`, `tests/verificar.sh`, `tests/test_diferencial.py`, `scripts/check.sh`, `.claude/`, `.github/`.
- Nombres de columnas y pestañas solo como constantes en `sheets_io.py`.
- Nunca pidas ni imprimas credenciales; usa `st.secrets`.
- Si un push añade imports nuevos desde `sheets_io`, Cloud puede cargar el módulo viejo: la app necesita Reboot (CONTEXT.md, 17 nov).

## Al entregar, declara qué NO se verificó

Las pruebas no cubren el Google Sheet real (permisos, cuotas, formatos), Apps Script, secrets ni el despliegue.
