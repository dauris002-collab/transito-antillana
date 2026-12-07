/**
 * RESPALDO DIARIO DEL SHEET DE TRÁNSITO — Antillana Comercial (v1, 6 dic 2026)
 *
 * QUÉ HACE: una vez al día copia TODO este Sheet a la carpeta «Respaldos Tránsito
 * Antillana» de tu Drive y conserva las últimas 14 copias (las más viejas van a la
 * Papelera, no se borran para siempre). No modifica el Sheet.
 *
 * SI FALLA: se manda un correo a la cuenta dueña del script y la ejecución queda en rojo
 * en «Ejecuciones». Si el activador se apaga o nunca corre, NO hay correo: por eso
 * resp_estado() muestra cuándo fue el último respaldo bueno. Revísalo de vez en cuando.
 *
 * INSTALAR (una sola vez; este archivo va como un archivo más del proyecto del Sheet):
 *   1. Abre el editor de Apps Script del Sheet y pega este archivo (+ → Script).
 *   2. Elige la función resp_instalarActivador y pulsa Ejecutar. Google pedirá permisos
 *      sobre Drive, el Sheet y el correo: son los que usa este archivo.
 *   3. Elige resp_ahora y pulsa Ejecutar: hace un respaldo de prueba. Verifica la carpeta.
 *   4. Revisa «Activadores»: debe aparecer resp_ahora, diario, de 1 a 2 a. m.
 *
 * NOTA: un respaldo en la misma cuenta de Google no protege contra perder la cuenta.
 * Baja de vez en cuando el .xlsx desde la app (Herramientas → Respaldo).
 *
 * No define onOpen ni menús: no choca con «Limpieza tránsito». Todas las funciones
 * llevan el prefijo resp_ por la misma razón.
 */

var RESP_CARPETA = 'Respaldos Tránsito Antillana';
var RESP_PREFIJO = 'Respaldo Embarques Antillana ';
var RESP_CONSERVAR = 14;
var RESP_HORA = 1; // 1 = entre la 1:00 y las 2:00 (zona horaria del proyecto)

function resp_ahora() {
  var inicio = new Date();
  try {
    var resultado = resp_hacerCopia_();
    PropertiesService.getScriptProperties().setProperty('ULTIMO_RESPALDO_OK', inicio.toISOString());
    console.log('Respaldo OK: ' + resultado.nombre + ' | copias en la carpeta: ' + resultado.copias +
                ' | a la papelera: ' + resultado.papelera);
    return resultado;
  } catch (e) {
    resp_avisarFallo_(e);
    throw e; // la ejecución queda en rojo y no se anota como respaldo bueno
  }
}

function resp_hacerCopia_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  if (!ss) throw new Error('Este script debe estar ligado al Sheet (Extensiones → Apps Script).');
  var carpeta = resp_carpeta_();
  var tz = Session.getScriptTimeZone();
  var nombre = RESP_PREFIJO + Utilities.formatDate(new Date(), tz, 'yyyy-MM-dd HHmm');

  var copia = DriveApp.getFileById(ss.getId()).makeCopy(nombre, carpeta);

  // Verificación: la copia abre y trae las mismas pestañas que el original.
  var hojasOrigen = ss.getSheets().map(function (h) { return h.getName(); });
  var hojasCopia = SpreadsheetApp.openById(copia.getId()).getSheets().map(function (h) { return h.getName(); });
  if (hojasOrigen.length !== hojasCopia.length || hojasOrigen.join('|') !== hojasCopia.join('|')) {
    copia.setTrashed(true); // una copia incompleta no cuenta como respaldo
    throw new Error('La copia no coincide con el original (pestañas: ' + hojasOrigen.length +
                    ' vs ' + hojasCopia.length + '). Se envió a la papelera.');
  }

  var papelera = resp_rotar_(carpeta, copia.getId());
  return { nombre: nombre, copias: resp_listar_(carpeta).length, papelera: papelera };
}

function resp_carpeta_() {
  var it = DriveApp.getFoldersByName(RESP_CARPETA);
  return it.hasNext() ? it.next() : DriveApp.createFolder(RESP_CARPETA);
}

// Solo toca archivos de ESTA carpeta cuyo nombre empieza con el prefijo; nunca el recién creado.
function resp_listar_(carpeta) {
  var lista = [];
  var it = carpeta.getFiles();
  while (it.hasNext()) {
    var f = it.next();
    if (f.getName().indexOf(RESP_PREFIJO) === 0) lista.push({ f: f, t: f.getDateCreated().getTime() });
  }
  lista.sort(function (a, b) { return b.t - a.t; }); // más nuevas primero
  return lista;
}

function resp_rotar_(carpeta, idNueva) {
  var lista = resp_listar_(carpeta);
  var enPapelera = 0;
  for (var i = RESP_CONSERVAR; i < lista.length; i++) {
    if (lista[i].f.getId() === idNueva) continue;
    lista[i].f.setTrashed(true);
    enPapelera++;
  }
  return enPapelera;
}

function resp_avisarFallo_(e) {
  try {
    var correo = Session.getEffectiveUser().getEmail();
    if (!correo) return;
    MailApp.sendEmail(correo, 'FALLÓ el respaldo diario del Sheet de Tránsito',
      'El respaldo automático no se pudo completar.\n\nError: ' + (e && e.message ? e.message : e) +
      '\n\nÚltimo respaldo bueno: ' + (PropertiesService.getScriptProperties().getProperty('ULTIMO_RESPALDO_OK') || 'ninguno registrado') +
      '\n\nRevisa Apps Script → Ejecuciones.');
  } catch (e2) {
    console.error('No se pudo enviar el correo de aviso: ' + e2);
  }
}

function resp_instalarActivador() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'resp_ahora') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('resp_ahora').timeBased().everyDays(1).atHour(RESP_HORA).create();
  console.log('Activador instalado: resp_ahora, diario, entre las ' + RESP_HORA + ':00 y las ' + (RESP_HORA + 1) + ':00.');
}

function resp_estado() {
  var ultimo = PropertiesService.getScriptProperties().getProperty('ULTIMO_RESPALDO_OK');
  var activos = ScriptApp.getProjectTriggers().filter(function (t) { return t.getHandlerFunction() === 'resp_ahora'; }).length;
  var copias = resp_listar_(resp_carpeta_()).length;
  var texto = 'Último respaldo bueno: ' + (ultimo || 'ninguno registrado') +
              '\nActivadores instalados: ' + activos + (activos ? '' : '  ← NO HAY ACTIVADOR: corre resp_instalarActivador') +
              '\nCopias en la carpeta: ' + copias;
  console.log(texto);
  return texto;
}
