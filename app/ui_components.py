import streamlit as st
import streamlit.components.v1 as components
import requests
import base64
from datetime import date, datetime
from pathlib import Path
import fitz  # PyMuPDF
from config.settings import (
    settings,
    validate_nro_reparto_digits,
    get_min_digits_for_sucursal,
    get_valid_sucursales,
    is_valid_sucursal_for_empresa,
    SUCURSALES_INTERPROVINCIAL,
    SUCURSALES_OTAPEYA
)
from services.file_manager import get_network_unc_path, resolve_accessible_folder

API_URL = settings.API_URL

_fragment = getattr(st, "fragment", getattr(st, "experimental_fragment", lambda fn: fn))


@st.cache_resource
def get_http_session() -> requests.Session:
    """Reusable HTTP session with TCP keep-alive for faster Streamlit <-> FastAPI communication."""
    session = requests.Session()
    return session


def extract_api_error(res: requests.Response, fallback: str = "Error desconocido") -> str:
    """Safely extracts an error message from a FastAPI response without crashing on non-JSON bodies."""
    try:
        data = res.json()
        if isinstance(data, dict) and data.get("detail"):
            return str(data["detail"])
    except Exception:
        pass
    text = (res.text or "").strip()
    return text[:300] if text else f"{fallback} (HTTP {res.status_code})"


@st.cache_data(ttl=30, show_spinner=False)
def fetch_all_repartos(api_url: str) -> list:
    res = get_http_session().get(f"{api_url}/api/repartos", timeout=(5, 20))
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=30, show_spinner=False)
def fetch_metrics(api_url: str, desde_iso: str = "", hasta_iso: str = "") -> dict:
    params = {}
    if desde_iso:
        params["desde"] = desde_iso
    if hasta_iso:
        params["hasta"] = hasta_iso
    res = get_http_session().get(f"{api_url}/api/metrics", params=params, timeout=(5, 20))
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=30, show_spinner=False)
def fetch_sucursales_stats(api_url: str) -> list:
    res = get_http_session().get(f"{api_url}/api/metrics/sucursales", timeout=(5, 15))
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=30, show_spinner=False)
def fetch_faltantes(api_url: str, sucursal: str, desde: int, hasta: int, empresa: str = "") -> dict:
    params = {"sucursal": sucursal, "desde": int(desde), "hasta": int(hasta)}
    if empresa:
        params["empresa"] = empresa
    res = get_http_session().get(f"{api_url}/api/metrics/faltantes", params=params, timeout=(5, 20))
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=30, show_spinner=False)
def fetch_users(api_url: str) -> list:
    res = get_http_session().get(f"{api_url}/api/auth/users", timeout=(5, 15))
    res.raise_for_status()
    return res.json()


@st.cache_data(ttl=30, show_spinner=False)
def fetch_reparto_files(api_url: str, rep_id: int) -> list:
    res = get_http_session().get(f"{api_url}/api/repartos/{rep_id}/files", timeout=(5, 15))
    res.raise_for_status()
    return res.json()


def invalidate_data_cache():
    """Clears API data caches after any write/mutation without discarding rendered PDF page images."""
    for fn in (
        fetch_all_repartos,
        fetch_metrics,
        fetch_sucursales_stats,
        fetch_faltantes,
        fetch_users,
        fetch_reparto_files,
    ):
        fn.clear()


def get_browser_client_ip() -> str:
    """Best-effort detection of the browser client IP via Streamlit context."""
    try:
        ctx = getattr(st, "context", None)
        if ctx is not None:
            ip = getattr(ctx, "ip_address", None)
            if ip:
                return str(ip).strip()
    except Exception:
        pass
    return ""


def handle_open_reparto_folder(rep_id: int, api_url: str = None):
    """
    Requests opening the reparto folder.
    If the user is on the same PC as the server, opens Windows Explorer locally.
    If the user is accessing remotely over LAN, shows a copyable UNC network path instead.
    """
    target_api = api_url or API_URL
    client_ip = get_browser_client_ip()
    params = {"client_ip": client_ip} if client_ip else None
    try:
        res_open = get_http_session().post(f"{target_api}/api/repartos/{rep_id}/open", params=params, timeout=(5, 15))
        if res_open.status_code == 200:
            payload = res_open.json()
            if payload.get("status") == "remote":
                unc_p = payload.get("unc_path", "")
                st.info("🌐 Estás conectado desde otra PC de la red. Copiá y pegá esta ruta en tu Explorador de Windows (`Win + E`):")
                st.code(unc_p, language=None)
            else:
                st.toast("Carpeta abierta en el Explorador de Archivos.")
        else:
            st.error(extract_api_error(res_open, "Error al abrir la carpeta."))
    except Exception as ex:
        st.error(f"Error de conexión: {ex}")


@st.cache_data(max_entries=128, show_spinner=False)
def _get_pdf_page_count(pdf_path_str: str, mtime_ns: int) -> int:
    doc = fitz.open(pdf_path_str)
    try:
        return len(doc)
    finally:
        doc.close()


@st.cache_data(max_entries=64, show_spinner=False)
def _render_pdf_page_b64(pdf_path_str: str, mtime_ns: int, page_idx: int, dpi: int = 160) -> str:
    doc = fitz.open(pdf_path_str)
    try:
        safe_idx = max(0, min(page_idx, len(doc) - 1))
        page = doc[safe_idx]
        pix = page.get_pixmap(dpi=dpi)
        return base64.b64encode(pix.tobytes("png")).decode("utf-8")
    finally:
        doc.close()


@st.cache_data(max_entries=32, show_spinner=False)
def _fetch_remote_pdf_bytes(api_url: str, rep_id: int, filename: str) -> bytes:
    from urllib.parse import quote
    url = f"{api_url}/api/repartos/{rep_id}/files/{quote(filename)}"
    res = get_http_session().get(url, timeout=(5, 25))
    res.raise_for_status()
    return res.content


@st.cache_data(max_entries=64, show_spinner=False)
def _render_pdf_bytes_page_b64(pdf_bytes: bytes, page_idx: int, dpi: int = 160) -> tuple:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        num_pages = len(doc)
        if num_pages == 0:
            return 0, ""
        safe_idx = max(0, min(page_idx, num_pages - 1))
        page = doc[safe_idx]
        pix = page.get_pixmap(dpi=dpi)
        return num_pages, base64.b64encode(pix.tobytes("png")).decode("utf-8")
    finally:
        doc.close()

def render_interactive_pdf_viewer(b64_img: str, height: int = 580):
    """Renders a responsive, interactive pan & zoom PDF image viewer with zero external dependencies."""
    html_code = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: #0f172a;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    user-select: none;
    -webkit-user-select: none;
  }}
  #viewer-container {{
    position: relative;
    width: 100%;
    height: {height}px;
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 8px;
    overflow: hidden;
  }}
  #controls {{
    position: absolute;
    bottom: 10px;
    right: 10px;
    z-index: 50;
    display: flex;
    align-items: center;
    gap: 6px;
    background: rgba(15, 23, 42, 0.9);
    padding: 4px 8px;
    border-radius: 6px;
    border: 1px solid #475569;
    box-shadow: 0 4px 12px rgba(0,0,0,0.5);
  }}
  .btn-zoom {{
    background: #334155;
    color: #f8fafc;
    border: 1px solid #475569;
    border-radius: 4px;
    width: 28px;
    height: 28px;
    font-size: 14px;
    font-weight: bold;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    outline: none;
    transition: background 0.15s, transform 0.1s;
  }}
  .btn-zoom:hover {{
    background: #475569;
    color: #38bdf8;
  }}
  .btn-zoom:active {{
    transform: scale(0.92);
  }}
  #zoom-label {{
    color: #94a3b8;
    font-size: 12px;
    font-weight: 600;
    padding: 0 6px;
    min-width: 48px;
    text-align: center;
  }}
  #hint {{
    position: absolute;
    bottom: 10px;
    left: 10px;
    max-width: calc(100% - 210px);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    z-index: 40;
    color: #94a3b8;
    font-size: 11px;
    background: rgba(15, 23, 42, 0.85);
    padding: 3px 8px;
    border-radius: 4px;
    pointer-events: none;
    border: 1px solid rgba(71, 85, 105, 0.5);
  }}
  #viewport {{
    width: 100%;
    height: 100%;
    position: relative;
    overflow: hidden;
    cursor: grab;
  }}
  #viewport:active {{
    cursor: grabbing;
  }}
  #content-wrapper {{
    position: absolute;
    top: 0;
    left: 0;
    transform-origin: 0 0;
    will-change: transform;
  }}
  #pdf-img {{
    display: block;
    box-shadow: 0 4px 25px rgba(0,0,0,0.7);
    border-radius: 2px;
  }}
</style>
</head>
<body>
  <div id="viewer-container">
    <div id="controls">
      <button class="btn-zoom" id="btn-in" title="Acercar (Rueda arriba)">➕</button>
      <button class="btn-zoom" id="btn-out" title="Alejar (Rueda abajo)">➖</button>
      <div id="zoom-label">100%</div>
      <button class="btn-zoom" id="btn-reset" title="Restablecer tamaño">↺</button>
    </div>
    <div id="hint">🔍 Rueda: Zoom • Clic: Arrastrar • Doble clic: Alternar aumento</div>
    <div id="viewport">
      <div id="content-wrapper">
        <img id="pdf-img" src="data:image/png;base64,{b64_img}" draggable="false" />
      </div>
    </div>
  </div>

  <script>
    const viewport = document.getElementById('viewport');
    const wrapper = document.getElementById('content-wrapper');
    const img = document.getElementById('pdf-img');
    const zoomLabel = document.getElementById('zoom-label');
    const btnIn = document.getElementById('btn-in');
    const btnOut = document.getElementById('btn-out');
    const btnReset = document.getElementById('btn-reset');

    let initialScale = 1.0;
    let currentScale = 1.0;
    let posX = 0;
    let posY = 0;
    let isDragging = false;
    let startX = 0;
    let startY = 0;

    function applyTransform() {{
      wrapper.style.transform = `translate(${{posX}}px, ${{posY}}px) scale(${{currentScale}})`;
      const pct = Math.round((currentScale / initialScale) * 100);
      zoomLabel.textContent = `${{pct}}%`;
    }}

    function initView() {{
      const vw = viewport.clientWidth || 500;
      const vh = viewport.clientHeight || {height};
      const nw = img.naturalWidth || 800;
      const nh = img.naturalHeight || 1100;

      // Fit page to width with 12px margin
      initialScale = Math.min((vw - 24) / nw, 1.0);
      currentScale = initialScale;
      posX = Math.max(12, (vw - nw * currentScale) / 2);
      posY = 10;
      applyTransform();
    }}

    img.onload = initView;
    if (img.complete) initView();

    // Pan / Dragging
    viewport.addEventListener('mousedown', (e) => {{
      if (e.button !== 0) return;
      isDragging = true;
      startX = e.clientX - posX;
      startY = e.clientY - posY;
      viewport.style.cursor = 'grabbing';
    }});

    window.addEventListener('mousemove', (e) => {{
      if (!isDragging) return;
      posX = e.clientX - startX;
      posY = e.clientY - startY;
      applyTransform();
    }});

    window.addEventListener('mouseup', () => {{
      if (isDragging) {{
        isDragging = false;
        viewport.style.cursor = 'grab';
      }}
    }});

    // Wheel Zoom centered on mouse pointer
    viewport.addEventListener('wheel', (e) => {{
      e.preventDefault();
      const delta = e.deltaY < 0 ? 1.15 : 0.87;
      zoomAtPoint(e.clientX, e.clientY, delta);
    }}, {{ passive: false }});

    function zoomAtPoint(clientX, clientY, factor) {{
      const rect = viewport.getBoundingClientRect();
      const mouseX = clientX - rect.left;
      const mouseY = clientY - rect.top;

      const contentX = (mouseX - posX) / currentScale;
      const contentY = (mouseY - posY) / currentScale;

      let newScale = currentScale * factor;
      const minScale = initialScale * 0.5;
      const maxScale = initialScale * 6.0;

      if (newScale < minScale) newScale = minScale;
      if (newScale > maxScale) newScale = maxScale;

      posX = mouseX - contentX * newScale;
      posY = mouseY - contentY * newScale;
      currentScale = newScale;
      applyTransform();
    }}

    // Zoom Buttons
    btnIn.addEventListener('click', () => {{
      const rect = viewport.getBoundingClientRect();
      zoomAtPoint(rect.left + rect.width / 2, rect.top + rect.height / 2, 1.25);
    }});

    btnOut.addEventListener('click', () => {{
      const rect = viewport.getBoundingClientRect();
      zoomAtPoint(rect.left + rect.width / 2, rect.top + rect.height / 2, 0.8);
    }});

    btnReset.addEventListener('click', initView);

    // Double click to toggle between 2x and overview
    viewport.addEventListener('dblclick', (e) => {{
      if (currentScale > initialScale * 1.5) {{
        initView();
      }} else {{
        zoomAtPoint(e.clientX, e.clientY, 2.0);
      }}
    }});
  </script>
</body>
</html>"""
    components.html(html_code, height=height + 10)

def inject_custom_css():
    """Injects high-quality premium CSS to override default Streamlit styles."""
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;600;700&display=swap');
        
        html, body, [class*="css"] {
            font-family: 'Outfit', sans-serif;
        }

        [data-testid="stAppViewContainer"] {
            overflow-anchor: none;
        }
        
        /* Main background and card styling */
        .main-header {
            font-size: 2.5rem;
            font-weight: 700;
            background: linear-gradient(135deg, #6366f1, #a855f7);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.5rem;
        }
        
        .sub-header {
            font-size: 1.1rem;
            color: #94a3b8;
            margin-bottom: 2rem;
        }
        
        /* Metric Cards */
        .card-container {
            display: flex;
            gap: 1rem;
            margin-bottom: 2rem;
        }
        
        .stat-card {
            flex: 1;
            background: rgba(30, 41, 59, 0.7);
            border: 1px solid rgba(255, 255, 255, 0.1);
            backdrop-filter: blur(10px);
            border-radius: 16px;
            padding: 1.5rem;
            text-align: center;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.15);
            transition: transform 0.3s ease, border-color 0.3s ease;
        }
        
        .stat-card:hover {
            transform: translateY(-5px);
            border-color: rgba(99, 102, 241, 0.4);
        }
        
        .stat-card.organized {
            border-left: 4px solid #10b981;
        }
        
        .stat-card.revision {
            border-left: 4px solid #f59e0b;
        }

        .stat-card.primary {
            border-left: 4px solid #3b82f6;
        }

        .stat-card.info {
            border-left: 4px solid #06b6d4;
        }

        .stat-card.purple {
            border-left: 4px solid #a855f7;
        }

        
        .stat-value {
            font-size: 2.2rem;
            font-weight: 700;
            margin-bottom: 0.2rem;
        }
        
        .stat-label {
            font-size: 0.9rem;
            font-weight: 600;
            color: #94a3b8;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }
        
        /* Interactive tables */
        .premium-table {
            width: 100%;
            border-collapse: collapse;
            margin: 1rem 0;
            font-size: 0.95rem;
            background: #1e293b;
            border-radius: 12px;
            overflow: hidden;
        }
        
        .premium-table th {
            background-color: #334155;
            color: #f8fafc;
            text-align: left;
            padding: 12px 16px;
            font-weight: 600;
        }
        
        .premium-table td {
            padding: 12px 16px;
            border-bottom: 1px solid #334155;
            color: #cbd5e1;
        }
        
        .premium-table tr:last-child td {
            border-bottom: none;
        }
        
        .premium-badge {
            display: inline-block;
            padding: 4px 8px;
            font-size: 0.75rem;
            font-weight: 700;
            border-radius: 9999px;
            text-transform: uppercase;
        }
        
        .badge-organized {
            background: rgba(16, 185, 129, 0.15);
            color: #10b981;
            border: 1px solid rgba(16, 185, 129, 0.3);
        }
        
        .badge-revision {
            background: rgba(245, 158, 11, 0.15);
            color: #f59e0b;
            border: 1px solid rgba(245, 158, 11, 0.3);
        }
        
        .badge-anulado {
            background: rgba(239, 68, 68, 0.15);
            color: #ef4444;
            border: 1px solid rgba(239, 68, 68, 0.3);
        }
        
        /* Buttons custom overrides */
        div.stButton > button:first-child {
            background: linear-gradient(135deg, #6366f1 0%, #a855f7 100%);
            color: white;
            border: none;
            padding: 0.6rem 1.8rem;
            font-weight: 600;
            border-radius: 10px;
            box-shadow: 0 4px 15px rgba(99, 102, 241, 0.3);
            transition: all 0.3s ease;
        }
        
        div.stButton > button:first-child:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(99, 102, 241, 0.5);
            background: linear-gradient(135deg, #4f46e5 0%, #9333ea 100%);
        }
        </style>
        """,
        unsafe_allow_html=True
    )

def render_header():
    """Renders the top branding of the application."""
    st.markdown('<div class="main-header">GestorArchivo</div>', unsafe_allow_html=True)
    st.markdown('<div class="sub-header">Digitalización y Organización Inteligente de Repartos</div>', unsafe_allow_html=True)

def render_stats(organized_count: int, revision_count: int, revision_label: str = "Requieren Revisión"):
    """Renders sleek glassmorphic stats cards."""
    st.markdown(
        f"""
        <div class="card-container">
            <div class="stat-card organized">
                <div class="stat-value" style="color: #10b981;">{organized_count}</div>
                <div class="stat-label">Organizados con Éxito</div>
            </div>
            <div class="stat-card revision">
                <div class="stat-value" style="color: #f59e0b;">{revision_count}</div>
                <div class="stat-label">{revision_label}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )

@_fragment
def _render_reparto_form_fragment(
    reparto: dict,
    on_resolve_callback,
    salida_path,
    modo_historico: bool,
    current_user,
    is_admin: bool,
    es_devuelto: bool,
    is_blocked_for_operator: bool
):
    """Isolated fragment for the left-column revision form so field edits never reload the page or PDF viewer."""
    rep_id = reparto['id']

    def _mark_active(rid=rep_id):
        st.session_state["active_revision_id"] = rid

    st.markdown("##### 🛠️ Datos del Reparto")
    
    if is_blocked_for_operator:
        st.warning(
            "🔒 **Edición Bloqueada para Operarios:** Este reparto fue devuelto a revisión para corrección de datos. "
            "Por seguridad, **únicamente los usuarios Administradores** tienen autorización para editar sus datos y re-organizarlo."
        )
    elif es_devuelto and is_admin:
        st.info(
            "ℹ️ **Reparto Devuelto a Revisión:** Estás editando este reparto con permisos de Administrador."
        )

    # Show motivo revision, missing, unsigned, excluded and found guias alerts
    if reparto.get("motivo_revision"):
        st.error(f"🛑 **Motivo de Revisión:** {reparto['motivo_revision']}")
    if reparto.get("guias_faltantes"):
        clean_falt = ", ".join(dict.fromkeys([g.strip() for g in reparto['guias_faltantes'].split(",") if g.strip()]))
        st.error(f"⚠️ **Guías Faltantes:** {clean_falt}")
    if reparto.get("guias_sin_firma"):
        clean_sf = ", ".join(dict.fromkeys([g.strip() for g in reparto['guias_sin_firma'].split(",") if g.strip()]))
        st.warning(f"✍️ **Guías Sin Firma:** {clean_sf}")
    if reparto.get("guias_no_entregadas"):
        clean_ne = ", ".join(dict.fromkeys([g.strip() for g in reparto['guias_no_entregadas'].split(",") if g.strip()]))
        st.info(f"🚫 **Guías No Entregadas (Marcadas 'NO' en Hoja):** {clean_ne}")
    if reparto.get("guias_encontradas"):
        clean_enc = ", ".join(dict.fromkeys([g.strip() for g in reparto['guias_encontradas'].split(",") if g.strip()]))
        with st.expander("✅ Guías Encontradas"):
            st.write(clean_enc)
    
    # Button to open the folder in File Explorer (or show UNC path if connected remotely)
    if st.button("📂 Abrir Carpeta en Explorador", key=f"open_rev_folder_{rep_id}", on_click=_mark_active, use_container_width=True):
        handle_open_reparto_folder(rep_id, API_URL)

    unc_rev_p = get_network_unc_path(reparto.get("ruta_nueva") or reparto.get("ruta_original") or "")
    if unc_rev_p and unc_rev_p != (reparto.get("ruta_nueva") or reparto.get("ruta_original")):
        st.caption(f"🌐 **Ruta de Red:** `{unc_rev_p}`")

    empresa_options = ["INTERPROVINCIAL", "OTAPEYA"]
    default_empresa_idx = 0
    if reparto["empresa"] in empresa_options:
        default_empresa_idx = empresa_options.index(reparto["empresa"])
        
    empresa = st.selectbox(
        "Empresa", 
        options=empresa_options, 
        index=default_empresa_idx,
        disabled=is_blocked_for_operator,
        key=f"emp_{rep_id}",
        on_change=_mark_active
    )
    
    # Default date parsing
    default_date = date.today()
    if reparto["fecha"]:
        try:
            default_date = datetime.strptime(reparto["fecha"], "%Y-%m-%d").date()
        except ValueError:
            pass
    
    fecha = st.date_input(
        "Fecha de Reparto", 
        value=default_date, 
        format="DD/MM/YYYY",
        disabled=is_blocked_for_operator,
        key=f"fecha_{rep_id}",
        on_change=_mark_active
    )
    
    suc_clean_cur = (reparto.get("sucursal") or "").upper().strip()
    emp_clean_cur = (empresa or reparto.get("empresa") or "").upper().strip()

    if emp_clean_cur == "OTAPEYA":
        valid_suc_list = "CC, BA, NQ"
        min_dig_hint = 1
        hint_label = "Sin mínimo de dígitos para Otapeya"
        placeholder_suc = "CC, BA o NQ"
    else:
        valid_suc_list = ", ".join(SUCURSALES_INTERPROVINCIAL.keys())
        min_dig_hint = get_min_digits_for_sucursal(suc_clean_cur, empresa="INTERPROVINCIAL")
        hint_label = f"Mínimo {min_dig_hint} dígitos para {suc_clean_cur or 'esta sucursal'}"
        placeholder_suc = "Ej. BB, CF, NQ, TD, VR, OL, GR, TA..."

    sucursal = st.text_input(
        f"Sucursal ({valid_suc_list})", 
        value=reparto["sucursal"] if reparto["sucursal"] else "",
        placeholder=placeholder_suc,
        disabled=is_blocked_for_operator,
        key=f"suc_{rep_id}",
        on_change=_mark_active
    )
    if emp_clean_cur == "OTAPEYA":
        st.caption("🏢 **Otapeya**: Únicamente `CC` (Casa Central / Bahía), `BA` (Capital) y `NQ` (Neuquén) — *Sin límite mínimo de dígitos*")
    
    nro_reparto = st.text_input(
        f"Número de Reparto ({hint_label})", 
        value=reparto["nro_reparto"] if reparto["nro_reparto"] else "",
        placeholder=f"Ej. {'138232' if min_dig_hint >= 6 else '123'}",
        disabled=is_blocked_for_operator,
        key=f"num_{rep_id}",
        on_change=_mark_active
    )
    
    # Resolution for missing guias
    resolucion_inputs = {}
    if reparto.get("guias_faltantes"):
        st.markdown("---")
        st.markdown("##### 🔍 Gestión de Guías Faltantes")
        st.info("Para cada guía que no se encontró físicamente, selecciona el motivo o ingresa una observación:")
        
        faltantes_list = list(dict.fromkeys([g.strip() for g in reparto["guias_faltantes"].split(",") if g.strip()]))
        
        opciones_resolucion = [
            "Guia Escaneada",
            "Vuelta a Deposito",
            "En REMISION",
            "Numeración inexistente",
            "Otro"
        ]
        
        for idx, g in enumerate(faltantes_list):
            st.markdown(f"**Guía `{g}`:**")
            col_est, col_obs = st.columns([1, 1])
            with col_est:
                estado_res = st.selectbox(
                    f"Estado / Motivo ({g})",
                    options=opciones_resolucion,
                    disabled=is_blocked_for_operator,
                    key=f"res_estado_{rep_id}_{idx}_{g}",
                    on_change=_mark_active
                )
            with col_obs:
                placeholder_obs = (
                    "Ej. Indicar número real de guía (ej. x.22.135744)..."
                    if estado_res == "Numeración inexistente"
                    else "Ej. Justificado por encargado..."
                )
                observacion = st.text_input(
                    f"Observación ({g})",
                    key=f"res_obs_{rep_id}_{idx}_{g}",
                    disabled=is_blocked_for_operator,
                    placeholder=placeholder_obs,
                    on_change=_mark_active
                )
                
            resolucion_inputs[g] = {
                "estado": estado_res,
                "observacion": observacion
            }

    # Resolution for unsigned guias
    resolucion_firma_inputs = {}
    if reparto.get("guias_sin_firma"):
        st.markdown("---")
        st.markdown("##### ✍️ Gestión de Guías Sin Firma")
        st.info("Las siguientes guías fueron digitalizadas pero **no tienen firma detectada**. Indica el motivo para autorizar el archivo:")
        
        sin_firma_list = list(dict.fromkeys([g.strip() for g in reparto["guias_sin_firma"].split(",") if g.strip()]))
        
        opciones_firma = [
            "Firma ilegible / Trazo tenue",
            "Entregado con conformidad verbal / digital",
            "Reclamar firma al chofer",
            "Firma en otra hoja / anexo",
            "Autorizado por supervisor"
        ]
        
        for idx, g in enumerate(sin_firma_list):
            st.markdown(f"**Guía `{g}`:**")
            col_est_f, col_obs_f = st.columns([1, 1])
            with col_est_f:
                estado_firma = st.selectbox(
                    f"Motivo sin firma ({g})",
                    options=opciones_firma,
                    disabled=is_blocked_for_operator,
                    key=f"res_firma_estado_{rep_id}_{idx}_{g}",
                    on_change=_mark_active
                )
            with col_obs_f:
                observacion_f = st.text_input(
                    f"Observación ({g})",
                    key=f"res_firma_obs_{rep_id}_{idx}_{g}",
                    disabled=is_blocked_for_operator,
                    placeholder="Ej. Cliente autorizó por WhatsApp / Reclamar a chofer...",
                    on_change=_mark_active
                )
                
            resolucion_firma_inputs[g] = {
                "estado": estado_firma,
                "observacion": observacion_f
            }
    
    # Resolve button & duplicate override
    st.write("")
    permitir_duplicado = st.checkbox(
        "⚠️ Permitir guardar como duplicado / reimpresión", 
        key=f"dup_{rep_id}",
        disabled=is_blocked_for_operator,
        on_change=_mark_active,
        help="Tilda esta opción si ya existe otro reparto con el mismo número pero deseas guardarlo igualmente."
    )
    
    if is_blocked_for_operator:
        st.button("🔒 Edición reservada exclusivamente para Administradores", key=f"btn_blocked_{rep_id}", disabled=True, use_container_width=True)
    elif st.button("✓ Guardar y Organizar Carpeta", key=f"btn_{rep_id}", on_click=_mark_active, use_container_width=True):
        suc_clean = sucursal.strip().upper()
        emp_clean = empresa.strip().upper()

        if emp_clean == "OTAPEYA":
            if suc_clean == "BB":
                suc_clean = "CC"
            elif suc_clean == "CF":
                suc_clean = "BA"

        is_valid_dig, act_dig, req_dig = validate_nro_reparto_digits(suc_clean, nro_reparto.strip(), empresa=emp_clean)

        if not sucursal.strip() or not nro_reparto.strip():
            st.error("Por favor completa los campos de Sucursal y Número de Reparto.")
        elif emp_clean == "OTAPEYA" and suc_clean not in ["CC", "BA", "NQ"]:
            st.error(f"Para OTAPEYA las únicas sucursales válidas son CC (Bahía), BA (Capital) y NQ (Neuquén). Ingresaste: '{suc_clean}'.")
        elif emp_clean == "INTERPROVINCIAL" and suc_clean in ["CC", "BA"]:
            st.error("Las siglas CC y BA pertenecen exclusivamente a Otapeya. Para Interprovincial utiliza BB (Bahía Blanca) o CF (Capital Federal).")
        elif not is_valid_sucursal_for_empresa(emp_clean, suc_clean):
            valid_list = ", ".join(get_valid_sucursales(emp_clean).keys())
            st.error(f"Por favor ingresa una sucursal válida para {emp_clean}. Debe ser una de: {valid_list}")
        elif not is_valid_dig:
            st.error(
                f"El número de reparto para la sucursal {suc_clean} es incompleto o inválido. "
                f"Requiere como mínimo {req_dig} dígitos numéricos (ingresaste: {act_dig})."
            )
        else:
            payload = {
                "empresa": empresa,
                "fecha": fecha.isoformat(),
                "sucursal": suc_clean,
                "nro_reparto": nro_reparto.strip(),
                "salida_path": salida_path.strip() if salida_path else None,
                "resolucion_guias_faltantes": resolucion_inputs if resolucion_inputs else None,
                "resolucion_guias_sin_firma": resolucion_firma_inputs if resolucion_firma_inputs else None,
                "modo_historico": modo_historico,
                "usuario_id": current_user.get("id") if current_user else None,
                "usuario_legajo": current_user.get("legajo") if current_user else None,
                "permitir_duplicado": permitir_duplicado
            }
            
            try:
                res = get_http_session().post(f"{API_URL}/api/repartos/{rep_id}/resolve", json=payload, timeout=(5, 60))
                if res.status_code == 200:
                    invalidate_data_cache()
                    st.success("Carpeta organizada y guardada con éxito.")
                    on_resolve_callback()
                else:
                    st.error(f"Error al procesar: {extract_api_error(res, 'Error desconocido')}")
            except Exception as e:
                st.error(f"Error de conexión con el servidor: {e}")

    if is_admin:
        st.write("")
        with st.popover("🗑️ Anular y Borrar Carpeta para Re-escanear", use_container_width=True):
            st.markdown("##### ⚠️ Confirmar Anulación y Borrado Físico")
            st.error(
                "Esta acción cambiará el estado del reparto a **ANULADO** en la base de datos y "
                "**eliminará definitivamente la carpeta física y sus PDFs de disco**, "
                "permitiendo volver a escanear este reparto desde cero sin conflictos."
            )
            motivo_anul = st.text_input(
                "Motivo de descarte:", 
                value="Re-escaneo desde cero por escaneo defectuoso", 
                key=f"motivo_anul_rev_{rep_id}",
                on_change=_mark_active
            )
            confirm_del = st.checkbox(
                "Confirmo la eliminación física permanente de los archivos en disco.", 
                key=f"chk_anul_rev_{rep_id}",
                on_change=_mark_active
            )
            if st.button("🚨 Eliminar Definitivamente y Anular", key=f"btn_anular_rev_{rep_id}", type="primary", disabled=not confirm_del, use_container_width=True):
                try:
                    payload_anul = {
                        "usuario_id": current_user.get("id") if current_user else None,
                        "usuario_legajo": current_user.get("legajo") if current_user else None,
                        "motivo": motivo_anul.strip() if motivo_anul else "Anulado para re-escaneo"
                    }
                    res_a = get_http_session().post(f"{API_URL}/api/repartos/{rep_id}/anular", json=payload_anul, timeout=(5, 30))
                    if res_a.status_code == 200:
                        invalidate_data_cache()
                        st.toast(f"✅ Reparto #{reparto.get('nro_reparto') or rep_id} anulado y eliminado del disco.")
                        on_resolve_callback()
                    else:
                        st.error(extract_api_error(res_a, "Error al anular reparto."))
                except Exception as ex_an:
                    st.error(f"Error de conexión: {ex_an}")


@_fragment
def _render_reparto_pdf_fragment(rep_id: int, folder_path_str: str):
    """
    Isolated fragment for the right-column PDF viewer so switching PDFs/pages never reloads the page or form.
    Resolves across local disk, network shares (UNC/A:\\), and falls back to backend API streaming for multi-PC access.
    """
    from urllib.parse import quote
    st.markdown("##### 📄 Visor de PDF")
    
    # 1. Try resolving accessible folder on disk / shared network drive
    resolved_dir = resolve_accessible_folder(folder_path_str, estado="EN_REVISION") if folder_path_str else None
    pdf_files = []
    if resolved_dir and resolved_dir.exists() and resolved_dir.is_dir():
        pdf_files = sorted(list(resolved_dir.glob("*.pdf")), key=lambda p: p.name)
    
    use_api_fallback = False
    if pdf_files:
        pdf_options = {p.name: p for p in pdf_files}
        pdf_names = list(pdf_options.keys())
    else:
        # 2. Fallback: fetch file list from backend API (for remote/multi-PC scenarios)
        pdf_options = {}
        pdf_names = []
        try:
            api_files = fetch_reparto_files(API_URL, rep_id)
            pdf_names = [f["name"] for f in api_files if f.get("name")]
            use_api_fallback = len(pdf_names) > 0
        except Exception:
            pass

    if not pdf_names:
        st.warning("No se encontraron archivos PDF accesibles en esta carpeta.")
        return

    # File selector with up/down quick navigation arrows
    sel_key = f"pdf_sel_{rep_id}"
    page_key = f"pdf_page_{rep_id}"

    if sel_key not in st.session_state or st.session_state[sel_key] not in pdf_names:
        st.session_state[sel_key] = pdf_names[0]

    cur_idx = pdf_names.index(st.session_state[sel_key])

    def _on_pdf_select(rid=rep_id, pk=page_key):
        st.session_state["active_revision_id"] = rid
        if pk in st.session_state:
            st.session_state[pk] = 1

    def _prev_pdf(rid=rep_id, k=sel_key, pk=page_key, names=pdf_names):
        st.session_state["active_revision_id"] = rid
        cur = st.session_state.get(k, names[0])
        idx = names.index(cur) if cur in names else 0
        if idx > 0:
            st.session_state[k] = names[idx - 1]
            if pk in st.session_state:
                st.session_state[pk] = 1

    def _next_pdf(rid=rep_id, k=sel_key, pk=page_key, names=pdf_names):
        st.session_state["active_revision_id"] = rid
        cur = st.session_state.get(k, names[0])
        idx = names.index(cur) if cur in names else 0
        if idx < len(names) - 1:
            st.session_state[k] = names[idx + 1]
            if pk in st.session_state:
                st.session_state[pk] = 1

    def _on_page_change(rid=rep_id):
        st.session_state["active_revision_id"] = rid

    if len(pdf_names) > 1:
        st.markdown(
            f"<div style='font-size: 0.85rem; color: #cbd5e1; margin-bottom: 4px;'>"
            f"Archivo PDF (<strong>{cur_idx + 1}</strong> de <strong>{len(pdf_names)}</strong>):</div>",
            unsafe_allow_html=True
        )
    c_pdf_sel, c_pdf_up, c_pdf_down = st.columns([6.5, 1, 1], gap="small")
    with c_pdf_sel:
        selected_pdf_name = st.selectbox(
            "Archivo PDF:",
            options=pdf_names,
            key=sel_key,
            on_change=_on_pdf_select,
            label_visibility="collapsed"
        )
    with c_pdf_up:
        st.button(
            "▲",
            key=f"pdf_prev_{rep_id}",
            on_click=_prev_pdf,
            disabled=(cur_idx <= 0),
            use_container_width=True,
            help="PDF anterior"
        )
    with c_pdf_down:
        st.button(
            "▼",
            key=f"pdf_next_{rep_id}",
            on_click=_next_pdf,
            disabled=(cur_idx >= len(pdf_names) - 1),
            use_container_width=True,
            help="PDF siguiente"
        )
    
    # Direct full-tab link in Chrome (URL-encoded for safety)
    st.markdown(
        f"<a href='{API_URL}/api/repartos/{rep_id}/files/{quote(selected_pdf_name)}' target='_blank' style='display:inline-block; margin-bottom: 8px; font-size: 0.85rem; color: #3b82f6; text-decoration: none; font-weight: bold;'>🔗 Abrir este PDF en pestaña completa de Chrome</a>",
        unsafe_allow_html=True
    )
    
    try:
        if not use_api_fallback:
            selected_pdf_path = pdf_options[selected_pdf_name]
            mtime_ns = selected_pdf_path.stat().st_mtime_ns
            num_pages = _get_pdf_page_count(str(selected_pdf_path), mtime_ns)
            
            if num_pages > 1:
                if page_key in st.session_state and st.session_state[page_key] > num_pages:
                    st.session_state[page_key] = 1
                page_num = st.number_input(
                    f"Página (1-{num_pages}):",
                    min_value=1,
                    max_value=num_pages,
                    value=1,
                    key=page_key,
                    on_change=_on_page_change
                )
            else:
                page_num = 1
                
            b64_img = _render_pdf_page_b64(str(selected_pdf_path), mtime_ns, page_num - 1, dpi=160)
        else:
            pdf_bytes = _fetch_remote_pdf_bytes(API_URL, rep_id, selected_pdf_name)
            cur_page = st.session_state.get(page_key, 1)
            num_pages, b64_img = _render_pdf_bytes_page_b64(pdf_bytes, cur_page - 1, dpi=160)
            if num_pages > 1:
                if page_key in st.session_state and st.session_state[page_key] > num_pages:
                    st.session_state[page_key] = 1
                page_num = st.number_input(
                    f"Página (1-{num_pages}):",
                    min_value=1,
                    max_value=num_pages,
                    value=1,
                    key=page_key,
                    on_change=_on_page_change
                )
                if page_num != cur_page:
                    _, b64_img = _render_pdf_bytes_page_b64(pdf_bytes, page_num - 1, dpi=160)
        
        if b64_img:
            render_interactive_pdf_viewer(b64_img, height=580)
        else:
            st.warning("El archivo PDF no contiene páginas visibles.")
        
    except Exception as pdf_err:
        st.error(f"Error al abrir o renderizar el PDF: {pdf_err}")


def render_reparto_row(reparto: dict, on_resolve_callback, salida_path=None, modo_historico=False, current_user=None):
    """Renders an interactive manual editor and PDF viewer inside a collapsible container for Revision items."""
    raw_folder = reparto.get('ruta_nueva') or reparto.get('ruta_original') or ""
    folder_path = Path(raw_folder) if raw_folder else Path("Sin_Ruta")
    folder_name = folder_path.name or f"Reparto_{reparto['id']}"
    
    # Only keep THIS specific reparto expanded if the user explicitly interacted with it
    is_active = (st.session_state.get("active_revision_id") == reparto['id'])
    
    is_admin = bool(current_user and current_user.get("rol") == "ADMIN")
    es_devuelto = bool(reparto.get("motivo_revision") and "Devuelto" in str(reparto.get("motivo_revision")))
    is_blocked_for_operator = bool(es_devuelto and not is_admin)
    op_info = reparto.get("usuario_legajo") or "S/A"

    badge_rev = " 🔄 [DEVUELTO A REVISIÓN]" if es_devuelto else ""
    with st.expander(f"📁 {folder_name}{badge_rev} | 👤 Operador: {op_info} (ID: {reparto['id']})", expanded=is_active):
        st.markdown(f"**Ruta actual de revisión:** `{reparto['ruta_nueva']}` &nbsp;|&nbsp; 👤 **Escaneado por:** `{op_info}`")
        
        # Split layout: Left column for the form, Right column for the PDF viewer (each isolated in its own fragment)
        col_form, col_pdf = st.columns([1, 1])
        
        with col_form:
            _render_reparto_form_fragment(
                reparto=reparto,
                on_resolve_callback=on_resolve_callback,
                salida_path=salida_path,
                modo_historico=modo_historico,
                current_user=current_user,
                is_admin=is_admin,
                es_devuelto=es_devuelto,
                is_blocked_for_operator=is_blocked_for_operator
            )
                        
        with col_pdf:
            _render_reparto_pdf_fragment(
                rep_id=reparto['id'],
                folder_path_str=str(folder_path)
            )

def render_metrics_tab(current_user: dict, api_url: str):
    """Renders the dedicated Admin Metrics & Productivity tab with operational KPIs and PDF export."""
    from datetime import date, datetime, timedelta
    import pandas as pd
    from services.metrics_service import (
        generate_metrics_pdf, 
        generate_missing_repartos_pdf,
        generate_audit_report_pdf
    )


    is_admin = bool(current_user and current_user.get("rol") == "ADMIN")
    user_name = current_user.get("nombre", "Administrador" if is_admin else "Operador")
    user_role_label = "Administrador" if is_admin else "Operador"

    if is_admin:
        st.markdown("### 📊 Rendimiento de Producción y Productividad de Operadores")
        st.markdown(
            "Panel exclusivo para **Administradores**. Supervisión en tiempo real del desempeño del OCR, "
            "volumen de digitalización diario, auditoría de correlatividad y rendimiento individual de los puestos de escáner."
        )
    else:
        st.markdown("### 📊 Métricas Operativas y Control de Repartos Faltantes")
        st.markdown(
            f"Bienvenido/a **{user_name}**. Supervisión en tiempo real del avance de digitalización "
            "y auditoría de números de repartos faltantes por sucursal."
        )

    # 1. Filter bar & PDF export button
    c_filt, c_custom1, c_custom2, c_btn = st.columns([2, 1.2, 1.2, 1.6])
    with c_filt:
        periodo_opcion = st.selectbox(
            "📅 Período de Análisis:",
            options=["Histórico Total", "Hoy", "Últimos 7 días", "Este Mes", "Rango Personalizado"],
            index=0,
            key="metrics_periodo_sel"
        )
    
    desde = None
    hasta = None
    today = date.today()

    if periodo_opcion == "Hoy":
        desde = today
        hasta = today
    elif periodo_opcion == "Últimos 7 días":
        desde = today - timedelta(days=7)
        hasta = today
    elif periodo_opcion == "Este Mes":
        desde = today.replace(day=1)
        hasta = today
    elif periodo_opcion == "Rango Personalizado":
        with c_custom1:
            desde = st.date_input("Desde:", value=today - timedelta(days=30), key="metrics_desde")
        with c_custom2:
            hasta = st.date_input("Hasta:", value=today, key="metrics_hasta")

    # Fetch metrics data (cached for 30s)
    desde_iso = desde.isoformat() if desde else ""
    hasta_iso = hasta.isoformat() if hasta else ""

    try:
        m_data = fetch_metrics(api_url, desde_iso, hasta_iso)
    except Exception as ex:
        st.error(f"Error al obtener métricas del servidor: {ex}")
        return

    # Export PDF button in c_btn (lazy on-demand PDF generation on click, no rerun)
    with c_btn:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        label_filt = periodo_opcion if periodo_opcion != "Rango Personalizado" else f"{desde} a {hasta}"
        st.download_button(
            label="📥 Exportar PDF",
            data=lambda: generate_metrics_pdf(
                m_data,
                filter_label=label_filt,
                admin_name=user_name,
                user_role=user_role_label
            ),
            file_name=f"reporte_metricas_{today.strftime('%Y%m%d')}.pdf",
            mime="application/pdf",
            on_click="ignore",
            use_container_width=True,
            type="primary",
            help="Descargar informe oficial de gestión en formato PDF para presentación o auditoría."
        )

    # ---------------- RESUMEN PERSONAL DEL OPERADOR (HOY Y SEMANA) ----------------
    user_legajo = str(current_user.get("legajo", ""))
    ops_dict = m_data.get("operadores_dict", {})
    my_op_stats = ops_dict.get(user_legajo) or next(
        (op for op in m_data.get("operadores", []) if str(op.get("legajo")) == user_legajo),
        None
    )

    if my_op_stats:
        hoy_p = my_op_stats.get("hoy_procesados", 0)
        hoy_org = my_op_stats.get("hoy_organizados", 0)
        hoy_rev = my_op_stats.get("hoy_en_revision", 0)
        hoy_pags_u = my_op_stats.get("hoy_paginas", 0)
        sem_p = my_op_stats.get("semana_procesados", 0)
        sem_org = my_op_stats.get("semana_organizados", 0)
        sem_rev = my_op_stats.get("semana_en_revision", 0)
        sem_pags_u = my_op_stats.get("semana_paginas", 0)
        tot_p = my_op_stats.get("total_procesados", 0)
        tot_org = my_op_stats.get("organizados", 0)
        tot_rev = my_op_stats.get("en_revision", 0)
        tot_pags_u = my_op_stats.get("total_paginas", 0)
        tasa_op = my_op_stats.get("tasa_ocr_exito", 100.0)
        part_pct = my_op_stats.get("porcentaje_participacion", 0.0)

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        with st.container(border=True):
            c_header1, c_header2 = st.columns([3, 1.2])
            with c_header1:
                st.markdown(f"#### 👤 Mi Rendimiento Individual — {user_name} (`Legajo {user_legajo}`)")
                st.caption("Resumen personal de tus repartos y páginas escaneadas en el día de hoy y acumulados en la semana en curso.")
            with c_header2:
                st.markdown(
                    f"<div style='text-align: right; padding-top: 5px;'>"
                    f"<span style='background: #1e293b; color: #94a3b8; border: 1px solid #334155; padding: 4px 10px; border-radius: 6px; font-weight: bold; font-size: 0.85rem;'>"
                    f"🏷️ Rol: {user_role_label}</span></div>",
                    unsafe_allow_html=True
                )

            col_u1, col_u2, col_u3, col_u4 = st.columns(4)
            with col_u1:
                st.markdown(
                    f"""
                    <div class="stat-card info">
                        <div class="stat-value" style="color: #06b6d4;">{hoy_p:,}</div>
                        <div class="stat-label">Mis Repartos Hoy</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
                st.caption(f"📄 **{hoy_pags_u:,}** págs. &nbsp;|&nbsp; ✓ **{hoy_org}** org. &nbsp;|&nbsp; ⚠️ **{hoy_rev}** rev.")
            with col_u2:
                st.markdown(
                    f"""
                    <div class="stat-card purple">
                        <div class="stat-value" style="color: #a855f7;">{sem_p:,}</div>
                        <div class="stat-label">Mis Repartos Esta Semana</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
                st.caption(f"📄 **{sem_pags_u:,}** págs. &nbsp;|&nbsp; ✓ **{sem_org}** org. &nbsp;|&nbsp; ⚠️ **{sem_rev}** rev.")
            with col_u3:
                st.markdown(
                    f"""
                    <div class="stat-card primary">
                        <div class="stat-value" style="color: #3b82f6;">{tot_p:,}</div>
                        <div class="stat-label">Mi Total Histórico</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
                st.caption(f"📄 **{tot_pags_u:,}** págs. &nbsp;|&nbsp; ✓ **{tot_org}** org. &nbsp;|&nbsp; ⚠️ **{tot_rev}** rev.")
            with col_u4:
                eff_color = "#10b981" if tasa_op >= 90 else ("#f59e0b" if tasa_op >= 75 else "#ef4444")
                st.markdown(
                    f"""
                    <div class="stat-card organized">
                        <div class="stat-value" style="color: {eff_color};">{tasa_op}%</div>
                        <div class="stat-label">Mi Efectividad OCR</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
                st.caption(f"🌟 **{part_pct}%** del total del equipo")

            my_daily = [
                row for row in m_data.get("paginas_por_persona_dia", [])
                if str(row.get("legajo")) == user_legajo
            ]
            if my_daily:
                with st.expander("📅 Ver mi detalle diario (Repartos y Páginas por Día)", expanded=False):
                    df_my_d = pd.DataFrame(my_daily)
                    df_my_d["Prom. Págs/Rep."] = df_my_d.apply(
                        lambda r: round(r["paginas"] / r["repartos"], 1) if r["repartos"] > 0 else 0.0, axis=1
                    )
                    df_my_d = df_my_d.rename(columns={
                        "fecha": "Fecha",
                        "repartos": "Repartos",
                        "paginas": "Páginas Escaneadas",
                        "organizados": "Organizados",
                        "en_revision": "En Revisión"
                    })
                    st.dataframe(
                        df_my_d[["Fecha", "Repartos", "Páginas Escaneadas", "Prom. Págs/Rep.", "Organizados", "En Revisión"]],
                        use_container_width=True,
                        hide_index=True
                    )

    st.markdown("---")

    # ---------------- PUNTO 1: PRODUCCIÓN Y RENDIMIENTO OPERATIVO ----------------
    st.markdown("#### 1. ⚙️ Indicadores de Rendimiento de Producción (OCR & Digitalización)")
    
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.markdown(
            f"""
            <div class="stat-card primary">
                <div class="stat-value" style="color: #3b82f6;">{m_data.get('total_procesados', 0):,}</div>
                <div class="stat-label">Total Repartos</div>
            </div>
            """, 
            unsafe_allow_html=True
        )
    with col2:
        st.markdown(
            f"""
            <div class="stat-card purple">
                <div class="stat-value" style="color: #a855f7;">{m_data.get('total_paginas', 0):,}</div>
                <div class="stat-label">Total Páginas</div>
            </div>
            """, 
            unsafe_allow_html=True
        )
    with col3:
        eff = m_data.get('tasa_ocr_exito', 100.0)
        eff_color = "#10b981" if eff >= 90 else ("#f59e0b" if eff >= 75 else "#ef4444")
        st.markdown(
            f"""
            <div class="stat-card organized">
                <div class="stat-value" style="color: {eff_color};">{eff}%</div>
                <div class="stat-label">Éxito Automático OCR</div>
            </div>
            """, 
            unsafe_allow_html=True
        )
    with col4:
        st.markdown(
            f"""
            <div class="stat-card info">
                <div class="stat-value" style="color: #06b6d4;">{m_data.get('hoy_procesados', 0):,}</div>
                <div class="stat-label">Repartos Hoy ({m_data.get('hoy_paginas', 0):,} págs.)</div>
            </div>
            """, 
            unsafe_allow_html=True
        )
    with col5:
        rev_count = m_data.get('en_revision', 0)
        rev_color = "#10b981" if rev_count == 0 else "#f59e0b"
        st.markdown(
            f"""
            <div class="stat-card revision">
                <div class="stat-value" style="color: {rev_color};">{rev_count:,}</div>
                <div class="stat-label">Requieren Revisión</div>
            </div>
            """, 
            unsafe_allow_html=True
        )

    # Submetrics strip
    st.markdown("<br>", unsafe_allow_html=True)
    c_sub1, c_sub2, c_sub3, c_sub4 = st.columns(4)
    with c_sub1:
        st.caption(f"📅 **Esta semana:** {m_data.get('semana_procesados', 0):,} rep. • 📄 **{m_data.get('semana_paginas', 0):,}** págs.")
    with c_sub2:
        st.caption(f"🗓️ **Este mes:** {m_data.get('mes_procesados', 0):,} rep. • 📄 **{m_data.get('mes_paginas', 0):,}** págs.")
    with c_sub3:
        st.caption(f"⚡ **Promedio diario:** {m_data.get('promedio_diario', 0)} rep/día • 📄 **{m_data.get('promedio_paginas_diario', 0)}** págs/día")
    with c_sub4:
        st.caption(f"📆 **Días activos registrados:** {m_data.get('dias_activos', 0)} días")

    # Daily evolution chart
    st.markdown("<br>", unsafe_allow_html=True)
    with st.container(border=True):
        c_ev_t, c_ev_m = st.columns([2.5, 1.5])
        with c_ev_t:
            st.markdown("##### 📈 Evolución Cronológica de Digitalización")
        with c_ev_m:
            evol_metric_mode = st.radio(
                "Métrica:",
                options=["Repartos por Día", "Páginas por Día"],
                horizontal=True,
                label_visibility="collapsed",
                key="metrics_evol_mode"
            )
        evol_data = m_data.get("evolucion_diaria", [])
        if evol_data:
            df_evol = pd.DataFrame(evol_data)
            if evol_metric_mode == "Páginas por Día":
                df_chart_p = df_evol.set_index("fecha")[["paginas"]].rename(columns={"paginas": "Páginas Escaneadas"})
                st.bar_chart(df_chart_p, color="#a855f7", use_container_width=True)
            else:
                df_evol = df_evol.rename(columns={
                    "organizados": "Organizados con Éxito",
                    "revision": "Enviados a Revisión"
                })
                df_chart = df_evol.set_index("fecha")[["Organizados con Éxito", "Enviados a Revisión"]]
                st.bar_chart(df_chart, color=["#10b981", "#f59e0b"], use_container_width=True)
        else:
            st.info("No hay datos de evolución para el período seleccionado.")

    # Contexto logístico: Distribución por Sucursal y Empresa
    with st.expander("🏢 Distribución de Volumen por Sucursal y Empresa (Contexto Logístico)", expanded=False):
        c_suc, c_emp = st.columns(2)
        with c_suc:
            st.markdown("##### Top Sucursales Activas")
            sucs = m_data.get("sucursales", [])
            if sucs:
                df_sucs = pd.DataFrame(sucs).set_index("sucursal")
                st.bar_chart(df_sucs, color="#0ea5e9", use_container_width=True)
            else:
                st.caption("Sin datos.")
        with c_emp:
            st.markdown("##### Distribución por Empresa")
            emps = m_data.get("empresas", [])
            if emps:
                df_emps = pd.DataFrame(emps).set_index("empresa")
                st.bar_chart(df_emps, color="#a855f7", use_container_width=True)
            else:
                st.caption("Sin datos.")

    # ---------------- PUNTO 2: PRODUCTIVIDAD POR OPERADOR (ADMIN ONLY) ----------------
    if is_admin:
        st.markdown("---")
        st.markdown("#### 2. 👤 Rendimiento y Productividad por Operador (Repartos y Páginas)")
        st.markdown("Monitorea el caudal de repartos y **páginas escaneadas** por cada miembro del equipo, tanto acumulado como **por día**.")

        # Offer one-click backfill if historical repartos still have 0 pages counted
        sin_pags_cnt = m_data.get("repartos_sin_paginas", 0)
        if sin_pags_cnt > 0:
            c_bf1, c_bf2 = st.columns([3, 1.5])
            with c_bf1:
                st.info(
                    f"ℹ️ Hay **{sin_pags_cnt:,}** reparto(s) en este período sin conteo de páginas registrado "
                    f"(escaneados antes de habilitar esta función). Podés calcular sus páginas automáticamente desde disco."
                )
            with c_bf2:
                st.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)
                if st.button("🔄 Calcular Páginas Históricas", key="btn_backfill_pages", use_container_width=True):
                    with st.spinner("Contando páginas PDF de repartos históricos en disco..."):
                        try:
                            r_bf = get_http_session().post(f"{api_url}/api/metrics/backfill-pages", timeout=(5, 180))
                            if r_bf.status_code == 200:
                                bf_res = r_bf.json()
                                invalidate_data_cache()
                                st.toast(
                                    f"✅ Actualizados {bf_res.get('actualizados', 0)} repartos "
                                    f"({bf_res.get('paginas_sumadas', 0):,} páginas contabilizadas)."
                                )
                                st.rerun()
                            else:
                                st.error(extract_api_error(r_bf, "No se pudo recalcular páginas."))
                        except Exception as ex_bf:
                            st.error(f"Error de conexión: {ex_bf}")

        operadores = m_data.get("operadores", [])
        if not operadores:
            st.info("No hay datos de operadores registrados para este período.")
        else:
            c_op_chart, c_op_table = st.columns([1.2, 1.8])
            
            # Chart
            with c_op_chart:
                with st.container(border=True):
                    st.markdown("##### 🏆 Caudal por Operador")
                    op_chart_mode = st.radio(
                        "Ver gráfico por:",
                        options=["Páginas Escaneadas", "Repartos Digitalizados"],
                        horizontal=True,
                        label_visibility="collapsed",
                        key="op_chart_metric_mode"
                    )
                    df_ops = pd.DataFrame(operadores)
                    df_ops["Operador"] = df_ops["nombre"] + " (" + df_ops["legajo"] + ")"
                    if op_chart_mode == "Páginas Escaneadas":
                        df_ops_chart = df_ops.set_index("Operador")[["total_paginas"]].rename(columns={"total_paginas": "Páginas Escaneadas"})
                        st.bar_chart(df_ops_chart, color="#a855f7", use_container_width=True)
                    else:
                        df_ops_chart = df_ops.set_index("Operador")[["total_procesados"]].rename(columns={"total_procesados": "Repartos Digitalizados"})
                        st.bar_chart(df_ops_chart, color="#6366f1", use_container_width=True)

            # Table
            with c_op_table:
                with st.container(border=True):
                    st.markdown("##### 📋 Desglose Detallado de Personal (Hoy y Semana)")
                    
                    for idx, op in enumerate(operadores):
                        medal = "🥇 " if idx == 0 and op['total_procesados'] > 0 else ("🥈 " if idx == 1 and op['total_procesados'] > 0 else "👤 ")
                        c_l1, c_l2, c_l3 = st.columns([2.4, 2.5, 1.5])
                        with c_l1:
                            st.markdown(f"**{medal}{op['nombre']}** (`Legajo {op['legajo']}`)")
                            st.caption(
                                f"Rol: `{op['rol']}` &nbsp;|&nbsp; 📁 **{op['total_procesados']:,}** rep. "
                                f"&nbsp;|&nbsp; 📄 **{op.get('total_paginas', 0):,}** págs."
                            )
                        with c_l2:
                            st.markdown(
                                f"📅 **Hoy:** **{op.get('hoy_procesados', 0):,}** rep. "
                                f"• 📄 **{op.get('hoy_paginas', 0):,}** págs. "
                                f"(✓{op.get('hoy_organizados', 0)}|⚠️{op.get('hoy_en_revision', 0)})"
                            )
                            st.caption(
                                f"🗓️ **Semana:** **{op.get('semana_procesados', 0):,}** rep. "
                                f"• 📄 **{op.get('semana_paginas', 0):,}** págs."
                            )
                        with c_l3:
                            pct = op.get('porcentaje_participacion', 0.0)
                            pct_pags = op.get('porcentaje_paginas', 0.0)
                            st.markdown(f"**{pct}%** rep. / **{pct_pags}%** págs.")
                            st.progress(min(pct / 100.0, 1.0))
                        if idx < len(operadores) - 1:
                            st.markdown("<hr style='margin: 6px 0; border: 0.5px solid #334155;'>", unsafe_allow_html=True)

        # ---------------- DESGLOSE: PÁGINAS ESCANEADAS POR PERSONA Y POR DÍA ----------------
        st.markdown("<br>", unsafe_allow_html=True)
        with st.container(border=True):
            st.markdown("##### 📄 Páginas y Repartos Escaneados por Persona y por Día")
            st.caption("Control diario de productividad individual: cuántas páginas y cuántos repartos escaneó cada persona cada día.")

            person_day_list = m_data.get("paginas_por_persona_dia", [])
            if not person_day_list:
                st.info("No hay registros diarios por persona en el período seleccionado.")
            else:
                df_pd_all = pd.DataFrame(person_day_list)
                df_pd_all["Operador"] = df_pd_all["nombre"] + " (" + df_pd_all["legajo"].astype(str) + ")"
                df_pd_all["Prom. Págs/Rep."] = df_pd_all.apply(
                    lambda r: round(r["paginas"] / r["repartos"], 1) if r["repartos"] > 0 else 0.0,
                    axis=1
                )

                op_filter_opts = ["Todos los operadores"] + sorted(df_pd_all["Operador"].unique().tolist())
                c_pd_f, c_pd_exp = st.columns([2.5, 1.5])
                with c_pd_f:
                    selected_op_filter = st.selectbox(
                        "Filtrar por persona:",
                        options=op_filter_opts,
                        index=0,
                        key="filter_pages_person_day"
                    )

                df_pd_view = (
                    df_pd_all if selected_op_filter == "Todos los operadores"
                    else df_pd_all[df_pd_all["Operador"] == selected_op_filter]
                ).copy()

                df_pd_detail = df_pd_view.rename(columns={
                    "fecha": "Fecha",
                    "legajo": "Legajo",
                    "nombre": "Nombre",
                    "repartos": "Repartos",
                    "paginas": "Páginas Escaneadas",
                    "organizados": "Organizados",
                    "en_revision": "En Revisión"
                })[["Fecha", "Legajo", "Nombre", "Repartos", "Páginas Escaneadas", "Prom. Págs/Rep.", "Organizados", "En Revisión"]]

                df_pivot_pags = df_pd_view.pivot_table(
                    index="fecha",
                    columns="Operador",
                    values="paginas",
                    aggfunc="sum",
                    fill_value=0
                ).sort_index(ascending=False)
                df_pivot_pags["Total Día"] = df_pivot_pags.sum(axis=1)
                df_pivot_pags.index.name = "Fecha"

                def _build_person_day_excel(detail_df: pd.DataFrame, pivot_df: pd.DataFrame) -> bytes:
                    import io
                    buf = io.BytesIO()
                    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                        detail_df.to_excel(writer, index=False, sheet_name="Detalle_Persona_Dia")
                        pivot_df.reset_index().to_excel(writer, index=False, sheet_name="Matriz_Paginas_Dia")
                    return buf.getvalue()

                with c_pd_exp:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    st.download_button(
                        label="📥 Exportar Excel (Persona × Día)",
                        data=lambda: _build_person_day_excel(df_pd_detail, df_pivot_pags),
                        file_name=f"paginas_por_persona_dia_{today.strftime('%Y%m%d')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        on_click="ignore",
                        use_container_width=True
                    )

                pd_tab_det, pd_tab_mat, pd_tab_graf = st.tabs([
                    "📋 Detalle Diario por Persona",
                    "🗓️ Matriz Día × Persona (Páginas)",
                    "📊 Gráfico Páginas por Persona y Día"
                ])

                with pd_tab_det:
                    st.dataframe(df_pd_detail, use_container_width=True, hide_index=True, height=340)

                with pd_tab_mat:
                    st.dataframe(df_pivot_pags, use_container_width=True, height=340)

                with pd_tab_graf:
                    df_chart_pd = df_pd_view.pivot_table(
                        index="fecha",
                        columns="Operador",
                        values="paginas",
                        aggfunc="sum",
                        fill_value=0
                    ).sort_index(ascending=True)
                    st.bar_chart(df_chart_pd, use_container_width=True)

    # ---------------- AUDITORÍA DE REPARTOS FALTANTES ----------------
    st.markdown("---")
    sec_num_falt = "3." if is_admin else "2."
    st.markdown(f"#### {sec_num_falt} 🔍 Auditoría de Repartos Faltantes (Control de Correlatividad)")
    st.markdown(
        "Detecta qué repartos faltan digitalizar analizando el intervalo entre el número de reparto "
        "**más bajo** y el **más alto** registrado en cada sucursal de forma 100% independiente."
    )

    # 1. Fetch available sucursales with their min and max (cached 30s)
    try:
        sucs_stats = fetch_sucursales_stats(api_url)
    except Exception:
        sucs_stats = []

    if not sucs_stats:
        st.info("No hay sucursales con repartos organizados registrados para analizar.")
    else:
        # Create (empresa, sucursal) options so shared sucursales like NQ never collide
        suc_map = {}
        suc_options = []
        for s in sucs_stats:
            emp_code = s.get("empresa") or ""
            key = s.get("key") or (f"{emp_code}|{s['codigo']}" if emp_code else s["codigo"])
            suc_map[key] = s
            suc_options.append(key)
        
        c_sel_suc, c_desde, c_hasta, c_pdf = st.columns([2, 1.2, 1.2, 1.8])
        
        with c_sel_suc:
            selected_suc_key = st.selectbox(
                "🏢 Seleccionar Empresa / Sucursal a Auditar:",
                options=suc_options,
                format_func=lambda k: (
                    f"{suc_map[k].get('empresa') + ' — ' if suc_map[k].get('empresa') else ''}"
                    f"{suc_map[k]['codigo']} ({suc_map[k]['nombre']}) [{suc_map[k]['total_repartos']} org.]"
                ),
                key="sel_suc_faltantes"
            )

        current_suc_info = suc_map[selected_suc_key]
        selected_suc_code = current_suc_info["codigo"]
        selected_empresa = current_suc_info.get("empresa")
        safe_key = selected_suc_key.replace("|", "_")
        min_auto = max(1, int(current_suc_info["min_reparto"]))
        max_auto = max(min_auto, int(current_suc_info["max_reparto"]))

        with c_desde:
            input_desde = st.number_input(
                "Reparto Desde (Mín):",
                min_value=1,
                value=min_auto,
                step=1,
                key=f"num_desde_{safe_key}",
                help="Por defecto se toma el reparto más bajo detectado en la base de datos."
            )

        hasta_key = f"num_hasta_{safe_key}"
        if hasta_key in st.session_state and st.session_state[hasta_key] < int(input_desde):
            st.session_state[hasta_key] = int(input_desde)
        default_hasta = max(int(input_desde), max_auto)

        with c_hasta:
            input_hasta = st.number_input(
                "Reparto Hasta (Máx):",
                min_value=int(input_desde),
                value=default_hasta,
                step=1,
                key=hasta_key,
                help="Por defecto se toma el reparto más alto detectado en la base de datos."
            )

        # Query faltantes for this (empresa, sucursal) & range (cached 30s)
        try:
            falt_data = fetch_faltantes(
                api_url,
                sucursal=selected_suc_code,
                desde=int(input_desde),
                hasta=int(input_hasta),
                empresa=selected_empresa or ""
            )
        except Exception as ex_f:
            st.error(f"Error al calcular repartos faltantes: {ex_f}")
            falt_data = None

        if falt_data:
            with c_pdf:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                emp_btn_lbl = f"{selected_empresa} - " if selected_empresa else ""
                emp_file_slug = f"{selected_empresa}_" if selected_empresa else ""
                st.download_button(
                    label=f"📥 Exportar Faltantes PDF ({emp_btn_lbl}{selected_suc_code})",
                    data=lambda: generate_missing_repartos_pdf(
                        falt_data,
                        admin_name=user_name,
                        user_role=user_role_label
                    ),
                    file_name=f"faltantes_{emp_file_slug}{selected_suc_code}_{input_desde}_{input_hasta}.pdf",
                    mime="application/pdf",
                    on_click="ignore",
                    use_container_width=True,
                    type="primary",
                    help="Descargar reporte oficial con el detalle de todos los tramos de repartos faltantes."
                )

            # KPI status cards
            col_k1, col_k2, col_k3, col_k4 = st.columns(4)
            with col_k1:
                st.markdown(
                    f"""
                    <div class="stat-card primary">
                        <div class="stat-value" style="color: #3b82f6;">{falt_data['total_en_rango']:,}</div>
                        <div class="stat-label">Total Teórico en Rango</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
            with col_k2:
                st.markdown(
                    f"""
                    <div class="stat-card organized">
                        <div class="stat-value" style="color: #10b981;">{falt_data['total_existentes']:,}</div>
                        <div class="stat-label">Digitalizados ({falt_data['porcentaje_cobertura']}%)</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
            with col_k3:
                st.markdown(
                    f"""
                    <div class="stat-card revision">
                        <div class="stat-value" style="color: #ef4444;">{falt_data['total_faltantes']:,}</div>
                        <div class="stat-label">Repartos Faltantes</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
            with col_k4:
                cant_tramos = len(falt_data.get('tramos', []))
                st.markdown(
                    f"""
                    <div class="stat-card purple">
                        <div class="stat-value" style="color: #a855f7;">{cant_tramos:,}</div>
                        <div class="stat-label">Tramos / Saltos Detectados</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )

            st.markdown("<br>", unsafe_allow_html=True)

            # Sub-tabs for detailed gap exploration
            subtab_tramos, subtab_buscar, subtab_listado = st.tabs([
                f"📋 Tramos y Bloques Faltantes ({cant_tramos})",
                "🔎 Verificador de Reparto Específico",
                "🔢 Listado Numérico"
            ])

            with subtab_tramos:
                tramos_list = falt_data.get("tramos", [])
                if not tramos_list:
                    st.success(f"🎉 ¡Correlatividad 100% Completa! No falta ningún reparto entre #{input_desde} y #{input_hasta}.")
                else:
                    st.caption("A continuación se detallan los saltos e intervalos donde se detectaron faltantes:")
                    
                    df_tramos = pd.DataFrame(tramos_list)
                    df_tramos["Tipo"] = df_tramos["cantidad"].apply(lambda c: "Individual (1 número)" if c == 1 else f"Bloque ({c:,} números)")
                    df_tramos["Desde"] = df_tramos["desde"].apply(lambda x: f"#{x}")
                    df_tramos["Hasta"] = df_tramos["hasta"].apply(lambda x: f"#{x}")
                    df_tramos = df_tramos.rename(columns={"cantidad": "Cantidad Faltante"})
                    df_tramos.index = df_tramos.index + 1
                    df_tramos.index.name = "N°"
                    
                    st.dataframe(
                        df_tramos[["Desde", "Hasta", "Cantidad Faltante", "Tipo"]],
                        use_container_width=True,
                        height=350
                    )

            with subtab_buscar:
                st.markdown("##### 🔎 Consultar si un Reparto está Digitalizado o Faltante")
                nro_query = st.number_input(
                    f"Ingrese número de reparto de {selected_suc_code}:",
                    min_value=1,
                    value=int(input_desde),
                    step=1,
                    key="query_single_reparto"
                )
                
                # Check status
                is_missing = False
                tramos_match = None
                for t in falt_data.get("tramos", []):
                    if t["desde"] <= nro_query <= t["hasta"]:
                        is_missing = True
                        tramos_match = t
                        break

                if nro_query < input_desde or nro_query > input_hasta:
                    st.info(f"El reparto #{nro_query} está fuera del rango actualmente evaluado (#{input_desde} a #{input_hasta}).")
                elif is_missing:
                    st.error(
                        f"⚠️ **REPARTO #{nro_query} FALTANTE:** Este reparto NO ha sido digitalizado aún en la sucursal {selected_suc_code}.\n\n"
                        f"Pertenece al tramo faltante desde **#{tramos_match['desde']}** hasta **#{tramos_match['hasta']}** ({tramos_match['cantidad']:,} faltantes en ese bloque)."
                    )
                else:
                    st.success(f"✅ **REPARTO #{nro_query} DIGITALIZADO:** Este reparto se encuentra registrado y organizado correctamente en la base de datos.")

            with subtab_listado:
                st.markdown("##### 🔢 Muestra de Números Faltantes Individuales")
                nums_list = falt_data.get("numeros_faltantes", [])
                if not nums_list:
                    st.success("No hay repartos faltantes.")
                else:
                    tot_all_missing = falt_data.get("total_numeros_faltantes", len(nums_list))
                    if tot_all_missing > len(nums_list):
                        st.info(f"Mostrando los primeros {len(nums_list):,} de {tot_all_missing:,} números faltantes (para descargar el informe completo de todos los tramos, utilice el botón de PDF arriba).")
                    
                    search_txt = st.text_input("Filtrar lista de números:", placeholder="Ej. 1578", key="filter_missing_nums")
                    filtered_nums = [n for n in nums_list if search_txt in str(n)] if search_txt else nums_list
                    
                    formatted_pills = " ".join([f"<span style='background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.3); padding: 3px 8px; border-radius: 6px; font-weight: 600; font-size: 0.85rem; margin: 2px; display: inline-block;'>#{n}</span>" for n in filtered_nums[:300]])
                    st.markdown(f"<div style='max-height: 250px; overflow-y: auto; padding: 10px; background: #0f172a; border-radius: 8px; border: 1px solid #334155;'>{formatted_pills}</div>", unsafe_allow_html=True)
                    if len(filtered_nums) > 300:
                        st.caption(f"Mostrando 300 de {len(filtered_nums)} números coincidentes.")

    # ---------------- PUNTO 4: AUDITORÍA MANUAL DE INTEGRIDAD (DISCO VS BD) (ADMIN ONLY) ----------------
    if is_admin:
        st.markdown("---")
        st.markdown("#### 4. 🛡️ Auditoría de Integridad: Almacenamiento Físico vs. Base de Datos")
        st.markdown(
            "Ejecuta un control cruzado manual para comparar cada registro de la base de datos contra el almacenamiento físico en disco. "
            "Permite auditar los repartos del **último año** (365 días) o el **histórico completo** para detectar carpetas faltantes o vacías."
        )

        c_audit_btn1, c_audit_btn2, c_audit_pdf = st.columns([1.3, 1.4, 1.8])
        with c_audit_btn1:
            btn_audit_year = st.button("📅 Auditoría (Último Año)", use_container_width=True, key="btn_run_integrity_audit_year", help="Auditar integridad física de repartos desde hace 1 año hasta la fecha.")
        with c_audit_btn2:
            btn_audit_total = st.button("🚀 Auditoría Total (Histórico)", type="primary", use_container_width=True, key="btn_run_integrity_audit_total", help="Auditar integridad física de todos los repartos registrados históricamente.")

        if btn_audit_year:
            with st.spinner("Auditando integridad física y base de datos (Último Año - 365 días)..."):
                try:
                    r_aud = get_http_session().post(f"{api_url}/api/metrics/audit/run", params={"dias_atras": 365}, timeout=(5, 120))
                    if r_aud.status_code == 200:
                        st.session_state["audit_results"] = r_aud.json()
                        st.session_state["audit_scope_label"] = "ultimo_ano"
                        st.toast("Auditoría del último año completada con éxito.")
                    else:
                        st.error(f"Error al ejecutar auditoría: {extract_api_error(r_aud)}")
                except Exception as ex_a:
                    st.error(f"Error de conexión con el backend: {ex_a}")

        if btn_audit_total:
            with st.spinner("Auditando integridad física y base de datos (Histórico Completo)..."):
                try:
                    r_aud = get_http_session().post(f"{api_url}/api/metrics/audit/run", timeout=(5, 180))
                    if r_aud.status_code == 200:
                        st.session_state["audit_results"] = r_aud.json()
                        st.session_state["audit_scope_label"] = "historico_completo"
                        st.toast("Auditoría histórica completa completada con éxito.")
                    else:
                        st.error(f"Error al ejecutar auditoría: {extract_api_error(r_aud)}")
                except Exception as ex_a:
                    st.error(f"Error de conexión con el backend: {ex_a}")

        audit_res = st.session_state.get("audit_results")
        if audit_res:
            with c_audit_pdf:
                scope_prefix = st.session_state.get("audit_scope_label", "auditoria")
                st.download_button(
                    label="📥 Descargar Informe en PDF",
                    data=lambda: generate_audit_report_pdf(
                        audit_res,
                        admin_name=user_name
                    ),
                    file_name=f"auditoria_integridad_{scope_prefix}_{today.strftime('%Y%m%d')}.pdf",
                    mime="application/pdf",
                    on_click="ignore",
                    use_container_width=True,
                    type="primary",
                    help="Descargar el informe oficial en PDF detallando todas las irregularidades encontradas."
                )

            # Status alert
            tot_irregs = audit_res.get("total_irregularidades", 0)
            periodo_txt = audit_res.get('desde', 'Histórico Completo')
            if periodo_txt != 'Histórico Completo' and audit_res.get('hasta'):
                periodo_txt = f"{periodo_txt} al {audit_res.get('hasta')}"

            if tot_irregs == 0:
                st.success(
                    f"✅ **¡Auditoría 100% Exitosa!** Se evaluaron **{audit_res['total_evaluados']:,}** repartos ({periodo_txt}) "
                    f"y todos cuentan con sus archivos físicos en disco."
                )
            else:
                st.warning(
                    f"⚠️ **Auditoría completada:** Se detectaron **{tot_irregs:,} irregularidades** en los {audit_res['total_evaluados']:,} "
                    f"repartos evaluados ({periodo_txt})."
                )

            if audit_res.get("unidades_estado"):
                st.caption(f"💾 **Estado de unidades:** {audit_res['unidades_estado']}")


            # KPI cards
            c_a1, c_a2, c_a3, c_a4 = st.columns(4)
            with c_a1:
                st.markdown(
                    f"""
                    <div class="stat-card primary">
                        <div class="stat-value" style="color: #3b82f6;">{audit_res['total_evaluados']:,}</div>
                        <div class="stat-label">Evaluados en BD</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
            with c_a2:
                st.markdown(
                    f"""
                    <div class="stat-card organized">
                        <div class="stat-value" style="color: #10b981;">{audit_res['verificados_ok']:,}</div>
                        <div class="stat-label">Verificados en Disco</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
            with c_a3:
                color_irr = "#ef4444" if tot_irregs > 0 else "#10b981"
                st.markdown(
                    f"""
                    <div class="stat-card revision">
                        <div class="stat-value" style="color: {color_irr};">{tot_irregs:,}</div>
                        <div class="stat-label">Irregularidades</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
            with c_a4:
                st.markdown(
                    f"""
                    <div class="stat-card purple">
                        <div class="stat-value" style="color: #8b5cf6;">{audit_res['tasa_integridad']}%</div>
                        <div class="stat-label">Integridad Física</div>
                    </div>
                    """, 
                    unsafe_allow_html=True
                )

            # Table of irregularities
            irreg_list = audit_res.get("irregularidades", [])
            if irreg_list:
                st.markdown("<br>", unsafe_allow_html=True)
                with st.container(border=True):
                    st.markdown(f"##### ⚠️ Listado de Irregularidades ({len(irreg_list):,})")
                    
                    df_irr = pd.DataFrame(irreg_list)
                    df_irr["Tipo"] = df_irr["tipo"].apply(
                        lambda t: "❌ Faltante en Disco" if t == "FALTANTE_EN_DISCO" else ("⚠️ Carpeta Vacía (0 PDFs)" if t == "CARPETA_VACIA" else t)
                    )
                    df_irr["Reparto"] = df_irr["reparto"].apply(lambda r: f"#{r}")
                    df_irr = df_irr.rename(columns={
                        "reparto": "Código",
                        "fecha": "Fecha Reparto",
                        "descripcion": "Descripción del Problema",
                        "ruta_esperada": "Ruta Esperada"
                    })
                    df_irr.index = df_irr.index + 1
                    df_irr.index.name = "N°"
                    
                    st.dataframe(
                        df_irr[["Código", "Fecha Reparto", "Tipo", "Descripción del Problema", "Ruta Esperada"]],
                        use_container_width=True,
                        height=350
                    )



