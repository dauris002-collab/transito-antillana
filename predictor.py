"""
predictor.py - Predictor de partida y costos (v7.4)
===================================================

Muestra dentro de la plataforma la herramienta que estima la partida arancelaria y el pago a Aduanas a partir del
histórico de DUA del grupo. No escribe nada: el cálculo corre en el navegador de quien la usa.

El repo es PÚBLICO y la herramienta lleva precios y números de declaración: aquí NO va ni un dato. La página completa
vive comprimida en un Google Sheet privado aparte (secret PREDICTOR_SHEET_ID), en la columna A de su primera pestaña:
A1 = "predictor|<partes>|<sha256>" y debajo una parte por fila. Ese archivo lo genera scripts/empacar_predictor.py.
Sin el secret, la sección no aparece.
"""

from __future__ import annotations

import base64
import gzip
import hashlib

import gspread
import streamlit as st
from google.oauth2.service_account import Credentials

from sheets_io import hoy_rd
from ui_encabezado import _AZUL_MOTOR_IBERICO, _BARCO, _CSS, _L, _MONEDA, _marca, _nodo, _punto

LARGO_PARTE = 30000   # Excel admite 32,767 caracteres por celda y Google Sheets 50,000


def a_filas(html: str) -> list:
    """El contenido de la columna A. El prefijo «p:» evita que Sheets tome una parte por fórmula o número."""
    texto = base64.b64encode(gzip.compress(html.encode("utf-8"), 9, mtime=0)).decode()
    partes = [texto[i:i + LARGO_PARTE] for i in range(0, len(texto), LARGO_PARTE)]
    return [f"predictor|{len(partes)}|{hashlib.sha256(texto.encode()).hexdigest()}"] + ["p:" + p for p in partes]


def de_filas(filas: list) -> str:
    """El HTML, o ValueError si falta o sobra algo (hoja a medio pegar, editada u otra hoja)."""
    cab = str(filas[0]).strip().split("|") if filas else []
    partes = [str(f).strip() for f in filas[1:] if str(f).strip()]
    texto = "".join(p[2:] for p in partes)
    if (len(cab) != 3 or cab[0] != "predictor" or str(len(partes)) != cab[1]
            or hashlib.sha256(texto.encode()).hexdigest() != cab[2]):
        raise ValueError("contenido incompleto")
    return gzip.decompress(base64.b64decode(texto)).decode("utf-8")


_CAJA = '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>'
_GLOBO = '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/>'


# La letra base de la plataforma crece en monitores grandes (20 y 24 px, DECISIONS #27) y un iframe no la hereda:
# la herramienta se amplía en la misma proporción y se ajusta si cambia el tamaño de la ventana.
_ESCALA = """<script>{const F=window.frameElement;if(F){const D=F.ownerDocument,W=D.defaultView,A=()=>{
const a=document.getElementById("app");if(a)a.style.zoom=(parseFloat(W.getComputedStyle(D.documentElement).fontSize)||16)/16;};
addEventListener("DOMContentLoaded",A);addEventListener("resize",A);}}</script></head>"""


# Barra «Atrás · Otro modelo · Cambiar partida · Borrar» (v7.6). Se agrega aquí y no en la página guardada en el
# Sheet, para no tener que volver a subirla. Las variables de la página viven dentro de un bloque: el código tiene
# que entrar en ese mismo bloque, justo después de su arranque (_ARRANQUE). Si la página cambia y esa línea ya no
# está, el Predictor abre como antes, sin la barra.
_ARRANQUE = "X=nuevo();pinta();})();"
_BARRA = r"""
{const est=document.createElement("style");est.textContent=".nb{display:flex;justify-content:center;gap:2px 30px;flex-wrap:wrap;margin:0 auto 14px}.nb button{border:0;background:none;color:var(--az);font-weight:700;padding:8px 4px;min-height:44px}.nb button.rj{color:#B4233A}.pie:has(>#at),.pie:has(>#nv){display:none}@media(max-width:600px){.nb{gap:2px 14px}.nb button{padding:8px 0;font-size:.92em}}";document.head.appendChild(est);
const hoja=$("hoja"),nb=document.createElement("nav");nb.className="nb";nb.setAttribute("aria-label","Consulta");hoja.before(nb);
const al=i=>{turno++;paso=i;pinta();arriba();};
const acciones={
 atras:()=>{if(paso)ir(paso-1);else{X.editar=true;X.sel=null;al(0);}},
 modelo:()=>{X={...nuevo(),tc:X.tc,emp:X.emp,ori:X.ori,modo:X.modo,ya:true};al(0);},
 partida:()=>{X.sel=null;X.duda=false;if(!X.fija&&X.r.L.length>1){turno++;paso=0;X.editar=false;riel();hoja.classList.remove("anc");cual();arriba();}else{X.editar=true;al(0);const q=$("q");q.value="";q.dispatchEvent(new Event("input"));}},
 borrar:()=>{const t=X.tc;X=nuevo();X.tc=t;al(0);}};
const barra=()=>{const hay=!!(X.desc&&X.r&&!X.r.nada),b=[["atras","‹ Atrás",paso>0||!!$("ns")],["modelo","Otro modelo",hay],["partida","Cambiar partida",hay&&!(paso===0&&$("ns"))],["borrar","Borrar",!!(X.desc||X.ori)]];
 const h=b.filter(x=>x[2]).map(x=>`<button type="button" data-a="${x[0]}"${x[0]==="borrar"?' class="rj"':""}>${x[1]}</button>`).join("");if(nb.innerHTML!==h)nb.innerHTML=h;nb.hidden=!h;};
nb.onclick=e=>{const a=e.target.dataset.a;if(a)acciones[a]();};
new MutationObserver(barra).observe(hoja,{childList:true,subtree:true});}
"""


def con_barra(html: str) -> str:
    return html.replace(_ARRANQUE, _ARRANQUE + _BARRA, 1)


def _encabezado() -> str:
    """Igual que el de Estatus de Pagos, con la ruta de una consulta. Se arma aquí y no en ui_encabezado para que
    publicar no exija un Reboot (nombres nuevos en un módulo ya cargado). La ruta es decorativa, como las demás."""
    c = "#1F5FA8"
    pasos = ((_CAJA, "Mercancía"), (_GLOBO, "País de origen"), (_BARCO, "Carga"), (_MONEDA, "Pago a Aduanas"))
    ruta = _L.join([_punto("#D80C27"), *(_nodo(i, c, t) for i, t in pasos), _punto(_AZUL_MOTOR_IBERICO)])
    return (f'{_CSS}<div class="eh">{_marca()}<div class="eh-ruta ancha">{ruta}</div>'
            '<div class="eh-titulo">Predictor de Partida y Costos</div>'
            f'<div class="eh-sub">Logística e Importaciones {hoy_rd().year}</div></div>')


def get_spreadsheet_predictor():
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"],
                                                  scopes=["https://www.googleapis.com/auth/spreadsheets"])
    cliente = gspread.authorize(creds)
    cliente.set_timeout((10, 30))
    return cliente.open_by_key(str(st.secrets["PREDICTOR_SHEET_ID"]).strip())


@st.cache_resource(ttl=3600, max_entries=1, show_spinner="Abriendo el Predictor…")
def _pagina() -> str:
    """Una lectura por hora para todos. Un fallo no se guarda: la próxima visita vuelve a intentarlo."""
    return de_filas(get_spreadsheet_predictor().worksheets()[0].col_values(1))


def _mensaje_error(e: Exception) -> str:
    codigo = getattr(getattr(e, "response", None), "status_code", None)
    if isinstance(e, PermissionError) or codigo == 403:
        return "El Sheet del Predictor rechazó el acceso. Verifica que esté compartido con la cuenta de servicio de la app."
    if isinstance(e, gspread.exceptions.SpreadsheetNotFound) or codigo == 404:
        return "No se encontró el Sheet del Predictor. Verifica el ID en el secret PREDICTOR_SHEET_ID."
    if isinstance(e, ValueError):
        return "El Sheet del Predictor está incompleto o fue editado. Hay que volver a subir su archivo."
    return "Google Sheets no respondió al abrir el Predictor. Espera unos segundos y pulsa ↻ Actualizar."


def panel_predictor() -> None:
    st.markdown(_encabezado(), unsafe_allow_html=True)
    try:
        html = _pagina()
    except Exception as e:  # noqa: BLE001
        st.error(_mensaje_error(e))
        return
    with st.container(key="predictor"):
        st.iframe(con_barra(html).replace("</head>", _ESCALA, 1), height="content")
