# CONTEXT.md — Plataforma de tránsito y pagos (Antillana Comercial)

Generado el 2026-10-01 leyendo el repo en el commit `93b2c6f`.
Fuente de cada dato: **[L]** leído en el código · **[D]** lo dijo Dauris en chats previos · **[?]** pendiente de confirmar.
Si algo de aquí contradice el código, manda el código: corrige este archivo.
Repo PÚBLICO: aquí no van credenciales, PINs, correos de cuentas de servicio ni URLs de la app.

## Qué es

App Streamlit (v7.6 [L]) sobre un Google Sheet vía gspread. Secciones: Tránsito (clave interna "Dashboard"; rótulo desde v5.57), Analítica (solo lectura), Histórico, Estatus de Pago y, solo para admin, Agregar, Editar, Carga masiva y Herramientas. Predictor (admin y viewer) aparece si existe el secret `PREDICTOR_SHEET_ID` (DECISIONS #84).
Despliegue: Streamlit Community Cloud, gratis, rama `main` [D]. No hay README.
- OJO (17 nov 2026): al subir a `main`, Community Cloud recarga los módulos cambiados en caliente y puede quedarse con la versión VIEJA de `sheets_io.py` en memoria. Si un módulo nuevo importa nombres nuevos de `sheets_io`, la app cae con ImportError hasta reiniciarla: después de un push así, Reboot desde share.streamlit.io (pasó con la v5.15, ~4 min caída).

## Capas (los imports solo van hacia abajo) [L]

```
calentador.py    hilo que mantiene calientes las lecturas (v5.43); lo arranca app.py.
sheets_io.py     constantes de columnas/pestañas, acceso a Sheets, caché, reintentos, bitácora. No importa módulos propios.
  ← logica.py        reglas de negocio puras, sin Streamlit.
  ← ui_tablero.py    piezas visuales de todas las pantallas (v6.0, v6.2 y v7.0, DECISIONS #70, #72 y #80): contenedores, tabla con filas que se abren, pie de tabla (páginas y descarga), «Datos por revisar», curvas, barras. Solo HTML/CSS y widgets; no importa nada de la app.
  ← trazabilidad.py  ruta de pasos (Llegada → … → Liquidado) y liquidación manual (v5.45); lo usan ui_componentes, vistas_admin y pagos.
  ← ui_componentes.py  CSS global, Tránsito y Puerto/Aeropuerto.
  ← ui_historico.py   filas del Histórico y de su lista Liquidación, y el cotejo.
  ← vistas_admin.py · pagos.py · analitica.py
  ← app.py           login, sesión, navegación.
```

Nombres de columnas y pestañas: por diseño viven solo como constantes en `sheets_io.py` [L]. Se cambian ahí, no como texto suelto en otro archivo.
Otros archivos: `tests/` (pruebas; Streamlit Cloud no las usa), `VERIFICAR.md`, `requirements.txt` (versiones fijadas), `.streamlit/config.toml` (tema claro, sin tracebacks, websocket comprimido desde v5.56).

## Google Sheet

Pestañas que usa la app [L]:
- 9 categorías de embarques activos: Montacargas, Construcción y Minería, Agrícola, Elevadores, Generadores, General, Aéreos, Carga Suelta, Consolidados.
- `Log AAAA` (v5.42): bitácora de años cerrados, movida desde `Log` con «Archivar años anteriores» (Herramientas). Se consulta en Herramientas → Bitácora → Año y sale en el respaldo.
- `Recibido (Mes)` (histórico), `Entrega Provisional` (decisión #29; se crea sola, antes de Pagos, cuando un admin abre esa pestaña de Estatus de Pago), `Pagos` y `Log` (bitácora). Pagos y Log se crean solas si no existen.
- `Pagos cerrados` (v7.5, DECISIONS #85): expedientes que salieron de Pagos; mismas columnas más `Motivo` y `Fecha_Cierre`. Se crea sola con el primer cierre. La app la lee en la misma llamada y la une a Pagos (`datos["pagos"]`, columna interna `Cerrado`; `FilaSheet` es la fila de SU pestaña). Solo se escribe al cerrar, al reabrir y al corregir un BL.
- Aéreo vs. marítimo es un dato de la FILA (`Via_Transporte`), no de la pestaña; vacío se trata como marítimo.

Columnas: la fuente de verdad son las constantes de `sheets_io.py` (`REQUIRED_COLUMNS`, `ALL_COLUMNS`, `OPCIONALES_CATEGORIA`, `COLUMNAS_RECIBIDO`, `COLUMNAS_PAGOS`, `COLUMNAS_LOG`, `CONCEPTOS_PAGO`, `MONEDA_CONCEPTO`). Los encabezados se comparan sin distinguir acentos, mayúsculas, espacios, guion bajo ni barra.
- Obligatorias en cada categoría: `BL`, `Descripcion`, `Cantidad`, `Pais_Origen`, `Llegada a Puerto (ETA)`.
- Opcionales por categoría (la app solo crea la columna si el dato trae valor): `Modelo_Serie`, `Fecha_Salida`, `OC`, `EE`, `Cliente` (v6.5, en las nueve; se siguen leyendo `CLIENTE / STOCK` y `CLIENTE_STOCK`, que era su nombre), `Empresa` (v5.0; solo se llena en General, Aéreos, Carga Suelta y Consolidados; en las demás categorías la empresa sale de la categoría y esa columna se ignora).
- `Fecha_Liquidado` (v5.45): en las categorías y en `Recibido (Mes)`. Con fecha = liquidado; vacío o texto que no es fecha = sin liquidar. La app la crea al marcar o archivar y viaja con el embarque.
- Del flujo: `¿Llegó? SI/NO`, `Fecha_Declaracion`, `Via_Transporte`, `Fecha_Actualizacion`, `Actualizado_Por`. `Dias en puerto` existe en el Sheet pero la app lo calcula en vivo y no lo escribe.
- Pagos: una fila por BL; 13 conceptos con moneda fija por columna; además `Empresa`, `Estado_Pago`, `Prioridad`, `Fecha_SinMora`, `Fecha_PagoRealizado`, `PagoRealizado_USD/DOP`, `Llegada`.
- [?] Fila 1 real de cada pestaña: no se puede leer desde el código. Pegarla aquí.

## Histórico de declaraciones SIGA: retirado (v5.35)

El código de la vista (`declaraciones.py` y la lectura en `sheets_io.py`) se borró en la v5.35 (DECISIONS #40). Queda solo `scripts/generar_historico_plataforma.py`, herramienta local que la app no usa. Para recuperarla: revertir el commit de la v5.35.

## Sheet de Repuesto y Taller: abonos (decisión #50)

- `ABONADO US` / `ABONADO RD$`: opcionales, acumulado de pagos parciales. `RESTANTE US` / `RESTANTE RD$`: fórmulas del Sheet (`ARRAYFORMULA` en la fila 1) que la app ignora. La app lee `A1:Z5000`.

## Sheet de órdenes de compra (decisión #37)

- Carga desde el PDF de SAP (22 dic 2026, DECISIONS): `carga_pdf.py` + `ordenes.leer_pdfs`; requiere `pdfplumber`.
- Flujo de repuesto (22 dic 2026, DECISIONS): `flujo_repuesto.py` arma los diez pasos; del BL en adelante lee Cargas (o la pestaña `Embarques` del Sheet de órdenes si el BL no está).
- Sheet aparte, la cuenta de servicio como EDITOR. Pestañas: `Órdenes` (llave: Orden de Compras), una pestaña POR RESPONSABLE (llave: Orden de Compras + Posición; sus nombres salen de `Listas → RESPONSABLE`) y, si existe, el `Desglose` heredado; `Instrucciones` y `Listas` no se leen como líneas. Columnas y alias en `ordenes.COLUMNAS_O` / `COLUMNAS_D` (desde el 22 dic 2026 el Sheet real tiene un solo «ESTATUS» y no lleva FECHA DE SOLICITUD, Solicitante, No. Parte ni PUERTO; el código las tolera).
- Módulo `ordenes.py` (lectura con caché 120 s y el mismo `token` de Entrega Provisional; fallos aislados). Escritura con candado, relectura en vivo, RAW por posición de encabezado, bitácora en el `Log` principal. Nunca borra celdas.
- Apps Script `apps_script/ordenes_onedit.gs` (activador instalable «Al editar»): sella FECHA ACTUALIZACIÓN y ACTUALIZADO POR de lo editado a mano en cualquier pestaña de responsable o en Órdenes. La zona horaria del Sheet debe ser Santo Domingo.
- Alta: crear el Sheet desde `Seguimiento_Ordenes_Compra_v3.xlsx` (Archivo → Importar; el v2 con `Desglose` sigue leyéndose), compartirlo con la cuenta de servicio como Editor, agregar el secret `ORDENES_SHEET_ID`, agregar PINs con `rol = "compras"` y reiniciar la app.

## Lectura y escritura [L]

- Lectura: UNA llamada `values_batch_get` trae todas las pestañas (`A1:AZ20000`), con caché de 45 s (`CACHE_TTL`). Un error de lectura no se cachea: se muestra la última lectura buena con su hora (`con_respaldo`, v7.0), también en Taller, Entrega Provisional y Órdenes. Mientras siga fallando nadie espera los reintentos: el calentador prueba por detrás y ↻ Actualizar fuerza otro intento (`PAUSA_TRAS_FALLO`). Sin ninguna lectura previa (`datos["vacia"]`) solo sale el error, nunca «no hay datos». Tope de 20.000 filas por pestaña, con aviso.
- Lectura caliente (v5.43, DECISIONS #48): esa caché y las de Taller, Entrega Provisional y Órdenes usan `refresh_mode="background"` (vencida se entrega y se relee aparte; tras 2×ttl se espera). `calentador.py` las toca cada 20 s desde un hilo del servidor. Llave de Entrega Provisional y Órdenes: `datos["token"]`, que sube solo con `invalidar_caches`. Tras subir a `main`, Reboot (el hilo viejo se detiene solo, pero el OJO del 17 nov sigue valiendo).
- Cálculos en memoria (v7.0, DECISIONS #80): se guardan por contenido y por día (`TTL_CALCULO`), no por 45 s. Las órdenes se arman una vez por lectura (`ordenes._armado`) y se comparten entre sesiones: nadie debe modificar lo que devuelve.
- Reintentos ante 429/500/502/503: hasta 5 intentos con esperas de 2, 4, 8 y 16 s.
- Escrituras (v5.63, DECISIONS #69): un borrado o un alta NO se repite a ciegas ante 500/502/503 o corte de red, porque Google puede haberlo aplicado; antes de repetir se mira la hoja (`_borrar_fila_bl`, `_agregar_filas`). Un candado por servidor (`_escritura`) evita que dos guardados se crucen y `_sin_repetir` ignora el doble clic. Tope de espera por llamada: `ESPERA_GOOGLE` (10 s para conectar, 30 s para responder).
- Tras guardar solo se releen las pestañas escritas; el resto sale de la última lectura (hasta 90 s de edad). `↻ Actualizar` relee el libro entero. Taller, Entrega Provisional y Órdenes no se releen al guardar en el libro principal: se renuevan con el calentador o con `↻ Actualizar`.
- La línea de `Log` se escribe en un hilo aparte; si falla, el aviso al admin sale en su siguiente clic.
- Escritura: por número de fila del Sheet, verificado contra el BL (`_localizar_fila`), y SOLO las celdas que cambian (`_peticiones_celdas`, v5.11): nunca se reescribe la fila entera. Si el BL está repetido y la pantalla quedó desactualizada, se niega a escribir. Corregir un BL desde «Editar» cambia también el de su fila de Pagos (`renombrar_bl_pagos`, v7.3); si se corrige directo en el Sheet, no. Después de escribir se invalidan las cachés. Encabezados: caché de 120 s.
- Estado en memoria del servidor (`st.cache_resource`): cliente gspread, índice de hojas y sesiones activas. Se pierde al reiniciar o redesplegar.
- [?] Cuotas de la API de Sheets: no están en el código. Verificar los valores vigentes en la documentación de Google.

## Acceso [L]

- Login por PIN de 4 dígitos. Roles `admin` (8 secciones + Órdenes de compra) y `viewer` (Dashboard, Analítica, Histórico, Estatus de Pago, Órdenes de compra solo lectura); `taller` (edita Repuesto y Taller); `compras` (Dashboard y Órdenes de compra, edita solo esa sección).
- Secrets esperados (solo nombres): `gcp_service_account`, `SHEET_ID`, `TALLER_SHEET_ID` (opcional), `ORDENES_SHEET_ID` (opcional, decisión #37), tabla `pins` (por PIN: nombre y rol; respaldo: `ADMIN_PIN` / `VIEWER_PIN`), `sla` (opcional: `llegada_a_puerto`, `recepcion_y_declaracion`, `retraso`).
- Sesión: token en la URL cuyo contenido vive en el servidor, atado a una huella del navegador. Vida 120 min (admin) / 720 min (viewer) / 480 min (taller y compras), con ventana deslizante.
- Sin bloqueo por intentos fallidos, solo 1 s de espera por intento (ver DECISIONS.md).

## Reglas de negocio que más se tocan [L]

- Tránsito (v5.0) = embarque sin llegada confirmada (`¿Llegó?` ≠ SI). Con `SI` deja de ser tránsito: sale de Todos y de cada categoría y se ve en la vista Puerto/Aeropuerto hasta que se archiva.
- Etapas activas: 2 (Llegada a puerto; Recepción y declaración). "Recibido en almacén" no es etapa: es la acción de archivar a `Recibido (Mes)`.
- `¿Llegó?` vacío ≠ `NO`. Con `SI`, el ETA vale como fecha real de llegada.
- Pagado = `Estado_Pago` dice "Pagado" O hay fecha en `Fecha_PagoRealizado` (`logica.py:719-720`).
- KPIs y totales de Pagos usan solo expedientes con montos (`TieneMontos`); los demás no entran (desde la v5.45 ya no se muestra el aviso con cuántos son).
- Aduanas / Adicionales (v6.8, DECISIONS #78): Aduanas = concepto `ADUANAS`; Adicionales = los otros 12, por moneda. Juntos dan «Total por pagar» y el total del plan.
- `Prioridad` 1-4; vacío queda debajo de todos, no equivale a 4.
- Analítica (v7.2, DECISIONS #81 y #82): mide los RECIBIDOS del período; los días, solo con las fechas completas y en orden. De Pagos usa la fecha de pago y la empresa, nunca montos. «Mercancía» sale de la categoría o, en las que dicen cómo viaja la carga, de la descripción (`analitica._mercancia`).
- Trazabilidad (v5.45, DECISIONS #51): vista Puerto/Aeropuerto e Histórico → Liquidación. «Liquidado» es manual; no se deduce de pagos ni de almacén.
- Fragmentos (v5.47, DECISIONS #53 y #80): Tránsito, Puerto, Pagos, Histórico, Analítica y cada pestaña de Órdenes recargan solo su parte. Streamlit les repite los datos de cuando se abrió la pantalla: un fragmento nuevo debe empezar por `ui_componentes.lectura_vigente`. Una escritura nueva ahí debe terminar en `st.rerun()` (app completa), o las demás vistas quedan con datos viejos.

## Pruebas (v5.11–v5.12, nov 2026) — cómo correrlas: VERIFICAR.md

Todo corre sin red y sin credenciales, contra un Google Sheet falso en memoria (`tests/fake_gspread.py`).
- `tests/test_e2e.py` — punta a punta: levanta la app completa (`app.py`) y recorre login por rol, cada sección, alta → llegada → declaración → almacén → reversa, correcciones, editar, eliminar, carga masiva, Pagos, Repuesto y Taller, fallos de Google (403/429/503) y 12 Sheets con datos sucios al azar.
- `tests/test_propiedades.py` — propiedades con entradas generadas (Hypothesis): fechas, montos, estado, orden del flujo, pagos y escrituras (una acción solo toca su fila; reintentar no duplica).
- `tests/test_diferencial.py` — las mismas entradas por la rama base y por la versión en trabajo; toda diferencia debe estar declarada en `CAMBIOS_ESPERADOS`.
- `tests/test_trazabilidad.py` — ruta de pasos, liquidación (marcar, quitar, archivar, revertir) y tiempo promedio de Entrega Provisional.
- `tests/navegador.py` (opcional) — servidor Streamlit real + Chrome sin ventana, con capturas de escritorio y celular.
- SIN pruebas, porque no se pueden hacer desde aquí: el Google Sheet real (permisos, cuotas, formatos y fórmulas reales), Apps Script, los secrets y el despliegue en Streamlit Cloud.

## Apps Script [L/D]

Verificado en la cuenta dueña del Sheet el 6 dic 2026 (solo lectura): «Mis activadores» mostraba **0** y el único proyecto era «Limpieza tránsito» (2 oct 2026, ligado al Sheet principal; menú manual, sin activadores; sus copias RESPALDO solo se hacen al ejecutarlo). **No había respaldo automático instalado.**

- `apps_script/respaldo.gs` (DECISIONS #49): copia diaria del Sheet a la carpeta «Respaldos Tránsito Antillana» de Drive, conserva 14, correo si falla. **INSTALADO el 6 dic 2026 (22:17 RD)** como archivo `respaldo.gs` del proyecto «Limpieza tránsito» y verificado: primera ejecución real OK (copia en la carpeta de Drive) y «Mis activadores» muestra 1 activador por tiempo para `resp_ahora`. Estar en el repo NO garantiza que siga corriendo: revisar con `resp_estado()` (último respaldo bueno, activador, copias). El 26 dic 2026 se vieron en Drive las copias automáticas de 14 madrugadas seguidas (12 al 25 dic, 1:01 a. m.). [?] Falta ver el correo de fallo. Solo cubre el Sheet principal: Órdenes de compra y Repuesto y Taller no tienen copia automática.
- `apps_script/ordenes_onedit.gs`: CONTEXT dice que su activador «Al editar» está instalado, pero el 6 dic 2026 ese script no aparecía ni como proyecto ni como activador en la cuenta dueña. [?] Confirmar dónde está instalado, o si falta.

## Riesgos conocidos (no son bugs) [D]

Google Sheets como base de datos (sin escrituras concurrentes reales); Community Cloud puede reaprovisionar la app; todo vive sobre cuentas personales de GitHub y Google Cloud; repo público.

## Pendiente de confirmar por Dauris

1. Fila 1 real de cada pestaña del Sheet.
2. Qué Apps Script está instalado y con qué frecuencia respalda.
3. Cuotas vigentes de la API de Sheets.
