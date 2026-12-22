---
name: verify
description: Verifica un cambio en transito-antillana antes de darlo por terminado: corre las comprobaciones y reporta qué quedó sin verificar. Úsala al terminar cualquier cambio de código.
---

1. Si el cambio toca escrituras al Sheet, pagos, fechas, acceso o reglas de negocio, o hay duda: `bash scripts/check.sh --full` (≈3,5 min). Si es solo visual: `bash scripts/check.sh` (≈20 s); la completa corre en el CI del PR. Si falla, corrige el código y repite; no toques pruebas ni los archivos protegidos de CLAUDE.md. Tras 3 intentos fallidos, detente y reporta.
2. Si el cambio toca la interfaz y hay Chrome y playwright: `python tests/navegador.py capturas/` y revisa las capturas de escritorio y celular. Si no están, dilo: esa parte quedó sin ver.
3. Si el cambio altera una ESCRITURA al Sheet, recuerda que solo se prueba con un BL de prueba en producción (VERIFICAR.md): pídeselo al usuario, no lo hagas tú.
4. Reporta en este orden: qué corrió y en qué estado; qué quedó SIN verificar (gspread real, Apps Script, secrets, despliegue, lo que no pudiste ver en navegador).
