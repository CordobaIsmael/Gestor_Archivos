import streamlit as st
import requests
import pandas as pd
from pathlib import Path
from datetime import datetime, date
import sys
import subprocess

# Add project root and app folder to sys.path
root_dir = Path(__file__).resolve().parent.parent
app_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))
if str(app_dir) not in sys.path:
    sys.path.insert(0, str(app_dir))

from config.settings import settings, get_persisted_paths, save_persisted_paths
from services.file_manager import get_network_unc_path

def select_directory_dialog(initial_dir: str) -> str:
    """Opens a native directory selector dialog in a separate subprocess to ensure thread safety."""
    cmd = [
        sys.executable, "-c",
        f"import tkinter as tk; from tkinter import filedialog; root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); print(filedialog.askdirectory(initialdir={repr(initial_dir)}))"
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return res.stdout.strip()
    except Exception:
        return ""

def format_date_display(fecha_str: str) -> str:
    """Formats a YYYY-MM-DD ISO date string to DD/MM/YYYY format for UI presentation."""
    if not fecha_str:
        return "N/A"
    try:
        return datetime.strptime(fecha_str, "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return fecha_str

from ui_components import (
    inject_custom_css, 
    render_header, 
    render_stats, 
    render_reparto_row,
    render_metrics_tab,
    handle_open_reparto_folder,
    get_http_session,
    extract_api_error,
    fetch_all_repartos,
    fetch_users,
    fetch_reparto_files,
    invalidate_data_cache
)
from urllib.parse import quote

# Configuration
st.set_page_config(
    page_title="GestorArchivo - Dashboard",
    page_icon="📁",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Inject CSS styles
inject_custom_css()

# Render branding
render_header()

API_URL = settings.API_URL

# ----------------- LOGIN SCREEN -----------------
if "user" not in st.session_state or st.session_state["user"] is None:
    # Intentar restaurar sesión persistente (permite que quede logueado hasta poner Salir)
    persisted_legajo = st.query_params.get("session_user")
    if persisted_legajo:
        try:
            r_val = get_http_session().get(f"{API_URL}/api/auth/user-by-legajo/{persisted_legajo}", timeout=(5, 10))
            if r_val.status_code == 200:
                st.session_state["user"] = r_val.json()["user"]
            else:
                st.query_params.clear()
        except Exception:
            pass

if "user" not in st.session_state or st.session_state["user"] is None:
    st.markdown("<br>", unsafe_allow_html=True)
    _, col_center, _ = st.columns([1, 2, 1])
    with col_center:
        with st.container(border=True):
            st.markdown("### 🔐 Acceso al Sistema")
            st.markdown("Ingrese su **Número de Usuario / Legajo** y **Contraseña / DNI** para operar su puesto de digitalización.")
            
            with st.form("login_form", clear_on_submit=False):
                legajo_input = st.text_input("👤 Número de Usuario / Legajo:", placeholder="Ej. 1101")
                password_input = st.text_input("🔑 Contraseña (DNI):", type="password", placeholder="••••••••")
                btn_login = st.form_submit_button("🚀 Iniciar Sesión", use_container_width=True)
                
                if btn_login:
                    if not legajo_input.strip() or not password_input.strip():
                        st.error("Por favor completa todos los campos.")
                    else:
                        try:
                            res_login = get_http_session().post(
                                f"{API_URL}/api/auth/login",
                                json={"legajo": legajo_input.strip(), "password": password_input.strip()},
                                timeout=(5, 15)
                            )
                            if res_login.status_code == 200:
                                user_logged = res_login.json()["user"]
                                st.session_state["user"] = user_logged
                                st.query_params["session_user"] = user_logged["legajo"]
                                invalidate_data_cache()
                                st.rerun()
                            else:
                                st.error(extract_api_error(res_login, "Credenciales incorrectas."))
                        except Exception as ex:
                            st.error(f"Error al conectar con el servidor: {ex}")
    st.stop()

# ----------------- LOGGED IN USER CONTEXT -----------------
current_user = st.session_state["user"]
if st.query_params.get("session_user") != current_user["legajo"]:
    st.query_params["session_user"] = current_user["legajo"]

def force_rerun():
    """Forces streamlit to refresh the entire dashboard (even from inside a fragment)."""
    st.session_state.pop("active_revision_id", None)
    try:
        st.rerun(scope="app")
    except TypeError:
        st.rerun()

# Fetch records from database (cached for 30s with keep-alive HTTP session)
all_repartos = []
try:
    all_repartos = fetch_all_repartos(API_URL)
except Exception as e:
    st.warning("El servidor backend no está respondiendo. Por favor, asegúrate de que el backend esté iniciado.")
    st.info("Puedes iniciar el servidor backend ejecutando el archivo `launcher.py` en tu terminal.")

# Sidebar user card & controls
st.sidebar.markdown(f"### 👤 Operador: `{current_user['legajo']}`")
st.sidebar.markdown(f"**Nombre:** {current_user['nombre']} &nbsp;|&nbsp; **Rol:** `{current_user['rol']}`")

# Environment indicator
if getattr(settings, "IS_LOCAL_SERVER", False):
    env_badge = "🖥️ **Entorno:** Servidor Local `(Disco A:\\)`"
else:
    env_badge = f"🌐 **Entorno:** Terminal de Red `(\\\\{getattr(settings, 'STORAGE_SERVER_IP', '192.168.0.99')})`"
st.sidebar.markdown(f"<small>{env_badge}</small>", unsafe_allow_html=True)

col_logout, col_pwd = st.sidebar.columns([1, 1])
with col_logout:
    if st.button("🚪 Salir", use_container_width=True):
        st.session_state["user"] = None
        st.query_params.clear()
        st.rerun()
with col_pwd:
    with st.popover("🔑 Clave"):
        st.markdown("##### Cambiar mi contraseña")
        p_act = st.text_input("Clave Actual:", type="password", key="p_act_input")
        p_new = st.text_input("Nueva Clave / DNI:", type="password", key="p_new_input")
        if st.button("Guardar Nueva Clave", key="btn_save_my_pwd", use_container_width=True):
            if not p_act.strip() or not p_new.strip():
                st.error("Completa ambos campos.")
            else:
                try:
                    r_chg = get_http_session().post(
                        f"{API_URL}/api/auth/users/{current_user['id']}/change-password",
                        json={"password_actual": p_act.strip(), "password_nueva": p_new.strip()},
                        timeout=(5, 15)
                    )
                    if r_chg.status_code == 200:
                        st.toast("Contraseña actualizada con éxito.")
                    else:
                        st.error(extract_api_error(r_chg, "Error al cambiar contraseña."))
                except Exception as ex:
                    st.error(f"Error: {ex}")

st.sidebar.markdown("---")
st.sidebar.markdown("### ⚙️ Panel de Operaciones")
st.sidebar.info(
    "Este sistema escanea la carpeta especificada para digitalizar y organizar automáticamente "
    "las carpetas según su **Hoja de Reparto**."
)

# Select processing mode
modo_seleccionado = st.sidebar.radio(
    "Modo de Digitalización:",
    options=[
        "Operación Estándar (Control Completo)",
        "Histórico Anterior (Flexible)"
    ],
    index=0,
    help=(
        "**Operación Estándar:** Valida metadatos oficiales y exige control de guías faltantes y firmas.\n\n"
        "**Histórico Anterior:** Digitaliza sin frenar a revisión por guías faltantes o firmas no detectadas."
    )
)

modo_historico = (modo_seleccionado == "Histórico Anterior (Flexible)")

# Action button to trigger processing
if st.sidebar.button("🚀 Procesar Entrada", type="primary", use_container_width=True):
    with st.spinner("Procesando archivos PDF en la carpeta de entrada..."):
        try:
            payload = {
                "path": str(Path(settings.ENTRADA).resolve()),
                "salida_path": None,
                "modo_historico": modo_historico,
                "usuario_id": current_user["id"],
                "usuario_legajo": current_user["legajo"]
            }
            res = get_http_session().post(f"{API_URL}/api/process", json=payload, timeout=(5, 300))
            if res.status_code == 200:
                data = res.json().get("data", {})
                organizados_res = data.get("organizados", [])
                revision_res = data.get("revision", [])
                st.session_state["process_feedback"] = {
                    "organizados": len(organizados_res),
                    "revision": len(revision_res)
                }
                invalidate_data_cache()
                st.rerun()
            else:
                st.sidebar.error(f"Error: {extract_api_error(res, 'Error desconocido')}")
        except Exception as e:
            st.sidebar.error(f"No se pudo conectar al servidor backend: {e}")

if st.sidebar.button("🔄 Actualizar Datos", use_container_width=True, help="Recargar inmediatamente los datos desde la base de datos"):
    invalidate_data_cache()
    st.rerun()

# Split by state
organizados = [r for r in all_repartos if r["estado"] == "ORGANIZADO"]
todas_revisiones = [r for r in all_repartos if r["estado"] == "EN_REVISION"]

# Filter revisions for the current logged-in user
mis_revisiones = [
    r for r in todas_revisiones 
    if r.get("usuario_id") == current_user["id"] or 
       (r.get("usuario_legajo") and str(r.get("usuario_legajo")).strip() == str(current_user["legajo"]).strip())
]

is_admin = (current_user.get("rol") == "ADMIN")

# Display stats cards (Operators see personal revisions; Admins see personal + team total)
if is_admin:
    rev_card_label = "Requieren Revisión" if len(todas_revisiones) == len(mis_revisiones) else f"Mis Revisiones ({len(todas_revisiones)} en equipo)"
    render_stats(len(organizados), len(mis_revisiones), revision_label=rev_card_label)
else:
    render_stats(len(organizados), len(mis_revisiones), revision_label="Mis Pendientes de Revisión")

# Feedback posterior al procesamiento
if st.session_state.get("process_feedback"):
    fb = st.session_state.pop("process_feedback")
    cant_org = fb.get("organizados", 0)
    cant_rev = fb.get("revision", 0)
    if cant_org > 0 or cant_rev > 0:
        if cant_rev > 0:
            st.warning(f"⚠️ **Procesamiento completado:** Se organizaron **{cant_org}** repartos y **{cant_rev}** fueron enviados a **Revisión**.")
        else:
            st.success(f"✅ **Procesamiento completado con éxito:** Se organizaron **{cant_org}** repartos.")
    else:
        st.info("ℹ️ No se encontraron nuevas carpetas con archivos PDF para procesar en la carpeta de Entrada.")

# Lazy navigation bar (only executes the selected view on each rerun)
if is_admin:
    if len(todas_revisiones) > len(mis_revisiones):
        tab_rev_label = f"⚠️ En Revisión ({len(mis_revisiones)} mías / {len(todas_revisiones)} total)"
    else:
        tab_rev_label = f"⚠️ En Revisión ({len(mis_revisiones)})"

    nav_options = ["revision", "search", "organizados", "metricas", "operadores"]
    nav_labels = {
        "revision": tab_rev_label,
        "search": "🔍 Buscar Reparto",
        "organizados": f"✓ Organizados ({len(organizados)})",
        "metricas": "📊 Métricas & Rendimiento",
        "operadores": "👥 Gestión de Operadores"
    }
else:
    nav_options = ["revision", "search", "organizados", "metricas"]
    nav_labels = {
        "revision": f"⚠️ En Revisión ({len(mis_revisiones)})",
        "search": "🔍 Buscar Reparto",
        "organizados": f"✓ Organizados ({len(organizados)})",
        "metricas": "📊 Métricas & Faltantes"
    }

if st.session_state.get("active_nav_tab") not in nav_options:
    st.session_state["active_nav_tab"] = "revision"

if hasattr(st, "segmented_control"):
    picked_tab = st.segmented_control(
        "Sección:",
        options=nav_options,
        format_func=lambda k: nav_labels[k],
        default=st.session_state["active_nav_tab"],
        selection_mode="single",
        label_visibility="collapsed",
        key="main_nav_control"
    )
    if picked_tab is not None:
        st.session_state["active_nav_tab"] = picked_tab
    active_tab = st.session_state["active_nav_tab"]
else:
    active_tab = st.radio(
        "Sección:",
        options=nav_options,
        format_func=lambda k: nav_labels[k],
        index=nav_options.index(st.session_state["active_nav_tab"]),
        horizontal=True,
        label_visibility="collapsed",
        key="main_nav_radio"
    )
    st.session_state["active_nav_tab"] = active_tab

st.markdown("---")

if active_tab == "revision":
    st.markdown("### 🛠️ Carpetas Pendientes de Identificación")
    st.markdown(
        "Las siguientes carpetas no contenían una **Hoja de Reparto** identificable o les faltaban "
        "metadatos críticos. Ingrese los datos manualmente para moverlas a la ramificación correcta."
    )
    
    if is_admin:
        col_adm_f1, col_adm_f2 = st.columns([2.5, 1.5])
        with col_adm_f1:
            admin_view_choice = st.radio(
                "Vista de revisión:",
                options=["Mis Revisiones", "Todas las Revisiones del Equipo"],
                index=0 if st.session_state.get("admin_rev_view_toggle") != "Todas las Revisiones del Equipo" else 1,
                horizontal=True,
                key="admin_rev_view_toggle",
                help="Alterna entre ver sólo los repartos enviados a revisión por tu usuario o supervisar todo lo pendiente del equipo."
            )
        with col_adm_f2:
            st.caption(f"👤 **Mis pendientes:** {len(mis_revisiones)} &nbsp;|&nbsp; 👥 **Total equipo:** {len(todas_revisiones)}")
            
        active_revision_list = mis_revisiones if admin_view_choice == "Mis Revisiones" else todas_revisiones
    else:
        active_revision_list = mis_revisiones

    if not active_revision_list:
        if is_admin and len(todas_revisiones) > 0 and admin_view_choice == "Mis Revisiones":
            st.info(f"✅ **No tienes carpetas pendientes enviadas por tu usuario.** Hay **{len(todas_revisiones)}** carpeta(s) pendientes de otros operadores en el equipo (puedes cambiar arriba a **'Todas las Revisiones del Equipo'** para visualizarlas).")
        else:
            st.success("¡Excelente! No hay carpetas pendientes de revisión.")
    else:
        # Pagination settings
        ITEMS_PER_PAGE = 10
        total_items = len(active_revision_list)
        import math
        total_pages = math.ceil(total_items / ITEMS_PER_PAGE) if total_items > 0 else 1
        
        # Initialize page state
        if "revision_page" not in st.session_state:
            st.session_state["revision_page"] = 1
            
        # Limit page bounds
        if st.session_state["revision_page"] > total_pages:
            st.session_state["revision_page"] = max(1, total_pages)
            
        current_page = st.session_state["revision_page"]
        
        # Render top pagination controls
        col_prev, col_page, col_next = st.columns([1, 2, 1])
        with col_prev:
            if st.button("⬅️ Anterior", disabled=(current_page == 1), key="page_prev_top", use_container_width=True):
                st.session_state["revision_page"] = current_page - 1
                st.rerun()
        with col_page:
            st.markdown(
                f"<div style='text-align: center; font-weight: bold;'>Página {current_page} de {total_pages}</div>"
                f"<div style='text-align: center; color: #888; font-size: 0.85rem;'>Mostrando {((current_page-1)*ITEMS_PER_PAGE)+1}-{min(total_items, current_page*ITEMS_PER_PAGE)} de {total_items} casos</div>",
                unsafe_allow_html=True
            )
        with col_next:
            if st.button("Siguiente ➡️", disabled=(current_page == total_pages), key="page_next_top", use_container_width=True):
                st.session_state["revision_page"] = current_page + 1
                st.rerun()
                
        st.markdown("---")
        
        # Get paginated slice
        start_idx = (current_page - 1) * ITEMS_PER_PAGE
        end_idx = start_idx + ITEMS_PER_PAGE
        paginated_revision = active_revision_list[start_idx:end_idx]
        
        for reparto in paginated_revision:
            render_reparto_row(
                reparto, 
                force_rerun, 
                salida_path=None,
                modo_historico=modo_historico,
                current_user=current_user
            )
            
        st.markdown("---")
        
        # Render bottom pagination controls
        col_prev_b, col_page_b, col_next_b = st.columns([1, 2, 1])
        with col_prev_b:
            if st.button("⬅️ Anterior", disabled=(current_page == 1), key="page_prev_bottom", use_container_width=True):
                st.session_state["revision_page"] = current_page - 1
                st.rerun()
        with col_page_b:
            st.markdown(
                f"<div style='text-align: center; font-weight: bold;'>Página {current_page} de {total_pages}</div>",
                unsafe_allow_html=True
            )
        with col_next_b:
            if st.button("Siguiente ➡️", disabled=(current_page == total_pages), key="page_next_bottom", use_container_width=True):
                st.session_state["revision_page"] = current_page + 1
                st.rerun()

elif active_tab == "search":
    st.markdown("### 🔍 Buscador Inteligente (Repartos y Guías Individuales)")
    st.markdown("Busca por **Número de Reparto** (ej: `138232`), **Sucursal** (`BB`, `NQN`), **Operador** (`1101`) o **Número de Guía Individual** (ej: `845563` o `BB.1.845563`).")
    
    search_query = st.text_input("Ingrese término de búsqueda:", value="", placeholder="Ej. 138232, 845563, BB.1.845563, NQN, 1101...")
    
    if search_query.strip():
        term = search_query.strip().upper()
        results = []
        for r in all_repartos:
            suc = (r["sucursal"] or "").upper()
            num = (r["nro_reparto"] or "").upper()
            emp = (r["empresa"] or "").upper()
            op = (r.get("usuario_legajo") or "").upper()
            enc = (r.get("guias_encontradas") or "").upper()
            fal = (r.get("guias_faltantes") or "").upper()
            noe = (r.get("guias_no_entregadas") or "").upper()
            full_code = f"{suc}_{num}"
            
            # Check match in any field
            matched_guia_info = None
            if term in enc:
                matched_guia_info = {"status": "DIGITALIZADA", "color": "#16a34a", "icon": "✅", "desc": "Digitalizada y presente en archivo"}
            elif term in fal:
                matched_guia_info = {"status": "FALTANTE", "color": "#dc2626", "icon": "⚠️", "desc": "Guía Faltante (no se encontró PDF al momento del escaneo)"}
            elif term in noe:
                matched_guia_info = {"status": "NO_ENTREGADA", "color": "#2563eb", "icon": "🚫", "desc": "Marcada como 'NO' entregada en Hoja de Reparto"}
                
            if (term in full_code or 
                term in num or 
                term in suc or 
                term in emp or
                term in op or
                matched_guia_info is not None):
                results.append((r, matched_guia_info))
                
        if not results:
            st.warning("No se encontraron repartos ni guías que coincidan con la búsqueda.")
        else:
            st.markdown(f"**Resultados encontrados: {len(results)}**")
            for r, matched_guia_info in results:
                if r["estado"] == "ORGANIZADO":
                    estado_badge = "badge-organized"
                    estado_text = "ORGANIZADO"
                elif r["estado"] == "EN_REVISION":
                    estado_badge = "badge-revision"
                    estado_text = "EN REVISIÓN"
                else:
                    estado_badge = "badge-anulado"
                    estado_text = "ANULADO"
                
                with st.container(border=True):
                    # If this was a match for an individual guía, display direct guia banner
                    if matched_guia_info:
                        st.markdown(
                            f"<div style='background-color: {matched_guia_info['color']}15; border-left: 4px solid {matched_guia_info['color']}; padding: 8px 12px; border-radius: 4px; margin-bottom: 10px;'>"
                            f"<strong>{matched_guia_info['icon']} Coincidencia de Guía Individual:</strong> <code>{term}</code> &nbsp;|&nbsp; "
                            f"<strong>Estado:</strong> {matched_guia_info['desc']}"
                            f"</div>",
                            unsafe_allow_html=True
                        )
                        
                    col_det, col_btn = st.columns([3, 1])
                    with col_det:
                        dup_badge = "<span style='background-color: #ef4444; color: white; padding: 2px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: bold; margin-left: 6px;'>DUPLICADO</span>" if r.get("es_duplicado") else ""
                        st.markdown(
                            f"**Reparto:** `{r['sucursal'] or '?'}_{r['nro_reparto'] or '?'}` &nbsp;&nbsp; "
                            f"<span class='premium-badge {estado_badge}'>{estado_text}</span>{dup_badge}", 
                            unsafe_allow_html=True
                        )
                        st.markdown(
                            f"**Empresa:** {r['empresa']} | **Fecha:** {format_date_display(r['fecha'])} | "
                            f"👤 **Operador:** `{r.get('usuario_legajo') or 'S/A'}`"
                        )
                        if r.get("estado") == "ANULADO":
                            f_anul_str = format_date_display(r.get('fecha_anulacion')) if r.get('fecha_anulacion') else "S/F"
                            st.markdown(
                                f"<div style='background-color: rgba(239, 68, 68, 0.1); border-left: 3px solid #ef4444; padding: 6px 10px; border-radius: 4px; margin-top: 6px; font-size: 0.85rem;'>"
                                f"❌ <strong>Reparto Anulado:</strong> {r.get('motivo_anulacion') or 'Descartado para re-escaneo'}<br/>"
                                f"<span style='color: #94a3b8;'>Anulado por: <code>{r.get('usuario_anulacion') or 'ADMIN'}</code> el {f_anul_str}. Archivos físicos eliminados de disco.</span>"
                                f"</div>",
                                unsafe_allow_html=True
                            )
                        if r.get("guias_faltantes"):
                            st.markdown(f"⚠️ **Guías Faltantes:** `{r['guias_faltantes'].replace(',', ', ')}`")
                        if r.get("guias_sin_firma"):
                            st.markdown(f"✍️ **Guías Sin Firma:** `{r['guias_sin_firma'].replace(',', ', ')}`")
                        if r.get("guias_no_entregadas"):
                            st.markdown(f"🚫 **Guías No Entregadas:** `{r['guias_no_entregadas'].replace(',', ', ')}`")
                        if r.get("estado") != "ANULADO":
                            ruta_espejo_disp = r.get('ruta_espejo') or r['ruta_nueva'] or r['ruta_original']
                            st.markdown(f"**Ruta Consulta (Espejo):** `{ruta_espejo_disp}`")
                            unc_disp = get_network_unc_path(ruta_espejo_disp)
                            if unc_disp and unc_disp != ruta_espejo_disp:
                                st.caption(f"🌐 **Ruta de Red (otras PCs):** `{unc_disp}`")
                        
                    with col_btn:
                        st.write("")
                        if r.get("estado") != "ANULADO":
                            if st.button("📂 Explorador Local", key=f"open_btn_{r['id']}", use_container_width=True):
                                handle_open_reparto_folder(r['id'], API_URL)
                                    
                            if is_admin and r.get("estado") == "ORGANIZADO":
                                with st.popover("🔄 Devolver a Revisión", use_container_width=True):
                                    st.markdown("##### ⚠️ Revertir a Revisión")
                                    st.write("Mueve la carpeta física de vuelta a `Revision/` para corregir datos erróneos de OCR (Empresa, Sucursal, Fecha o Nro de Reparto).")
                                    if st.button("Confirmar Devolución", key=f"btn_return_search_{r['id']}", type="primary", use_container_width=True):
                                        try:
                                            res_ret = get_http_session().post(
                                                f"{API_URL}/api/repartos/{r['id']}/return-to-revision",
                                                params={"usuario_id": current_user["id"]},
                                                timeout=(5, 30)
                                            )
                                            if res_ret.status_code == 200:
                                                invalidate_data_cache()
                                                st.toast("✅ Reparto devuelto a Revisión exitosamente.")
                                                st.rerun()
                                            else:
                                                st.error(extract_api_error(res_ret, "Error al devolver a revisión."))
                                        except Exception as ex:
                                            st.error(f"Error de conexión: {ex}")

                            if is_admin and r.get("estado") in ["ORGANIZADO", "EN_REVISION"]:
                                with st.popover("🗑️ Anular y Borrar", use_container_width=True):
                                    st.markdown("##### ⚠️ Confirmar Anulación y Borrado")
                                    st.error(
                                        "Esta acción cambiará el estado del reparto a **ANULADO** en la base de datos y "
                                        "**eliminará definitivamente la carpeta física y sus PDFs de disco**, "
                                        "permitiendo volver a escanear este reparto desde cero."
                                    )
                                    motivo_anul_s = st.text_input(
                                        "Motivo de anulación:", 
                                        value="Re-escaneo desde cero por escaneo defectuoso", 
                                        key=f"motivo_anul_search_{r['id']}"
                                    )
                                    confirm_del_s = st.checkbox(
                                        "Confirmo la eliminación física definitiva de los archivos en disco.", 
                                        key=f"chk_anul_search_{r['id']}"
                                    )
                                    if st.button("🚨 Eliminar Definitivamente y Anular", key=f"btn_anular_search_{r['id']}", type="primary", disabled=not confirm_del_s, use_container_width=True):
                                        try:
                                            payload_anul = {
                                                "usuario_id": current_user["id"],
                                                "usuario_legajo": current_user["legajo"],
                                                "motivo": motivo_anul_s.strip() if motivo_anul_s else "Anulado para re-escaneo"
                                            }
                                            res_an = get_http_session().post(f"{API_URL}/api/repartos/{r['id']}/anular", json=payload_anul, timeout=(5, 30))
                                            if res_an.status_code == 200:
                                                invalidate_data_cache()
                                                st.toast(f"✅ Reparto #{r.get('nro_reparto') or r['id']} anulado y eliminado del disco.")
                                                st.rerun()
                                            else:
                                                st.error(extract_api_error(res_an, "Error al anular."))
                                        except Exception as ex:
                                            st.error(f"Error de conexión: {ex}")
                        else:
                            st.caption("🔒 Archivos borrados")
                                
                    # Fetch and display web PDF files directly (cached 30s)
                    if r.get("estado") != "ANULADO":
                        with st.expander("📄 Ver / Descargar Documentos PDF de este Reparto"):
                            try:
                                pdf_list = fetch_reparto_files(API_URL, r['id'])
                                if not pdf_list:
                                    if r.get("estado") == "ORGANIZADO":
                                        st.info("Los documentos aún no aparecen en la unidad espejo (`Q:\\` / `O:\\`). Si se digitalizó recién, aguardá unos minutos a que sincronice el espejo.")
                                    else:
                                        st.info("No se encontraron archivos PDF en la carpeta de este reparto.")
                                else:
                                    for pdf_f in pdf_list:
                                        file_url = f"{API_URL}/api/repartos/{r['id']}/files/{quote(pdf_f['name'])}"
                                        c_f1, c_f2 = st.columns([3, 1])
                                        with c_f1:
                                            icon_p = "📋" if pdf_f.get("is_hoja") else "📄"
                                            st.markdown(f"{icon_p} **{pdf_f['name']}** <span style='color: #888; font-size: 0.8rem;'>({pdf_f['size_kb']} KB)</span>", unsafe_allow_html=True)
                                        with c_f2:
                                            st.markdown(
                                                f"<a href='{file_url}' target='_blank' style='display: inline-block; width: 100%; text-align: center; background-color: #2563eb; color: white; padding: 4px 8px; border-radius: 4px; text-decoration: none; font-size: 0.85rem; font-weight: bold;'>👁️ Ver PDF</a>",
                                                unsafe_allow_html=True
                                            )
                            except Exception as e_f:
                                st.error(f"Error al listar PDFs: {e_f}")

elif active_tab == "organizados":
    st.markdown("### 🗂️ Historial de Archivos Organizados")
    st.markdown("Lista de todas las carpetas procesadas y movidas a su estructura jerárquica correspondiente.")
    
    if not organizados:
        st.info("Aún no se han organizado carpetas. Agrega carpetas en `Entrada` y haz clic en **Procesar Entrada**.")
    else:
        # Build pandas DataFrame for display and export
        df_data = []
        for r in organizados:
            ruta_ori = Path(r["ruta_original"]).name if r.get("ruta_original") else "Sin ruta"
            
            df_data.append({
                "ID": r["id"],
                "Empresa": r["empresa"],
                "Fecha": format_date_display(r["fecha"]),
                "Sucursal": r["sucursal"],
                "Nro Reparto": r["nro_reparto"],
                "Páginas": r.get("cantidad_paginas") or 0,
                "Operador": r.get("usuario_legajo") or "S/A",
                "Duplicado": "⚠️ Sí" if r.get("es_duplicado") else "No",
                "Guías Faltantes": (r.get("guias_faltantes") or "").replace(",", ", ") if r.get("guias_faltantes") else "Ninguna",
                "Sin Firma": (r.get("guias_sin_firma") or "").replace(",", ", ") if r.get("guias_sin_firma") else "Ninguna",
                "No Entregadas": (r.get("guias_no_entregadas") or "").replace(",", ", ") if r.get("guias_no_entregadas") else "Ninguna",
                "Fecha Procesamiento": r.get("fecha_procesamiento") or "",
                "Carpeta Original": ruta_ori,
                "Ruta Consulta (Espejo)": r.get("ruta_espejo") or r.get("ruta_nueva") or ""
            })
            
        df = pd.DataFrame(df_data)

        # Excel Export Section (deferred on-demand generation on click, no rerun)
        def _build_excel_bytes(dataframe: pd.DataFrame) -> bytes:
            import io
            buf = io.BytesIO()
            with pd.ExcelWriter(buf, engine='openpyxl') as writer:
                dataframe.to_excel(writer, index=False, sheet_name="Repartos")
            return buf.getvalue()

        col_exp1, col_exp2 = st.columns([3, 1])
        with col_exp1:
            st.markdown(f"**Total de repartos organizados:** `{len(df)}`")
        with col_exp2:
            st.download_button(
                label="📥 Exportar a Excel (.xlsx)",
                data=lambda: _build_excel_bytes(df),
                file_name=f"Reporte_Repartos_{date.today().strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                on_click="ignore",
                use_container_width=True
            )
        
        selection_event = st.dataframe(
            df, 
            use_container_width=True, 
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            column_config={
                "ID": st.column_config.NumberColumn(width="small"),
                "Empresa": st.column_config.TextColumn(width="medium"),
                "Fecha": st.column_config.TextColumn(width="medium"),
                "Sucursal": st.column_config.TextColumn(width="small"),
                "Nro Reparto": st.column_config.TextColumn(width="medium"),
                "Páginas": st.column_config.NumberColumn(width="small"),
                "Operador": st.column_config.TextColumn(width="small"),
                "Duplicado": st.column_config.TextColumn(width="small"),
                "Guías Faltantes": st.column_config.TextColumn(width="medium"),
                "Sin Firma": st.column_config.TextColumn(width="medium"),
                "No Entregadas": st.column_config.TextColumn(width="medium"),
                "Fecha Procesamiento": st.column_config.TextColumn(width="medium"),
                "Carpeta Original": st.column_config.TextColumn(width="medium"),
                "Ruta Consulta (Espejo)": st.column_config.TextColumn(width="large"),
            }
        )
        
        # Check if a row is selected
        selected_rows = []
        if selection_event and hasattr(selection_event, "selection"):
            sel = selection_event.selection
            if isinstance(sel, dict):
                selected_rows = sel.get("rows", [])
            else:
                selected_rows = getattr(sel, "rows", [])
        elif isinstance(selection_event, dict) and "selection" in selection_event:
            selected_rows = selection_event["selection"].get("rows", [])
            
        if selected_rows:
            selected_idx = selected_rows[0]
            # Safely fetch the ID to handle sorting or any reindexing issues
            selected_id = df.iloc[selected_idx]["ID"]
            reparto_sel = next((r for r in organizados if r["id"] == selected_id), None)
            
            if reparto_sel:
                st.markdown("---")
                # Sleek container for the selected reparto
                with st.container(border=True):
                    col_info, col_action = st.columns([3, 1])
                    with col_info:
                        dup_badge_sel = " &nbsp;<span style='background-color: #ef4444; color: white; padding: 2px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: bold;'>⚠️ REPARTO DUPLICADO / REIMPRESIÓN</span>" if reparto_sel.get("es_duplicado") else ""
                        st.markdown(
                            f"📁 **Reparto Seleccionado:** `{reparto_sel['sucursal'] or '?'}_{reparto_sel['nro_reparto'] or '?'}`{dup_badge_sel} &nbsp;&nbsp;|&nbsp;&nbsp; "
                            f"**Empresa:** {reparto_sel['empresa']} &nbsp;&nbsp;|&nbsp;&nbsp; "
                            f"👤 **Operador:** `{reparto_sel.get('usuario_legajo') or 'S/A'}`",
                            unsafe_allow_html=True
                        )
                        ruta_sel_disp = reparto_sel.get('ruta_espejo') or reparto_sel['ruta_nueva'] or reparto_sel['ruta_original']
                        st.markdown(f"**Ruta Consulta (Espejo):** `{ruta_sel_disp}`")
                        if reparto_sel.get("guias_faltantes"):
                            st.markdown(f"⚠️ **Guías Faltantes:** `{reparto_sel['guias_faltantes'].replace(',', ', ')}`")
                        if reparto_sel.get("guias_sin_firma"):
                            st.markdown(f"✍️ **Guías Sin Firma:** `{reparto_sel['guias_sin_firma'].replace(',', ', ')}`")
                        if reparto_sel.get("guias_no_entregadas"):
                            st.markdown(f"🚫 **Guías No Entregadas (Marcadas 'NO' en Hoja):** `{reparto_sel['guias_no_entregadas'].replace(',', ', ')}`")
                        unc_sel_disp = get_network_unc_path(ruta_sel_disp)
                        if unc_sel_disp and unc_sel_disp != ruta_sel_disp:
                            st.caption(f"🌐 **Ruta de Red (otras PCs):** `{unc_sel_disp}`")
                    with col_action:
                        st.write("")  # Vertical alignment
                        if st.button("📂 Abrir Carpeta", key="btn_open_organized", use_container_width=True):
                            handle_open_reparto_folder(reparto_sel['id'], API_URL)

                        if is_admin:
                            with st.popover("🔄 Devolver a Revisión", use_container_width=True):
                                st.markdown("##### ⚠️ Revertir Reparto a Revisión")
                                st.write(f"Mueve la carpeta física de vuelta a `Revision/` para corregir datos erróneos de OCR (Empresa, Sucursal, Fecha o Nro de Reparto).")
                                if st.button("Confirmar Devolución", key=f"btn_confirm_return_{reparto_sel['id']}", type="primary", use_container_width=True):
                                    try:
                                        res_ret = get_http_session().post(
                                            f"{API_URL}/api/repartos/{reparto_sel['id']}/return-to-revision",
                                            params={"usuario_id": current_user["id"]},
                                            timeout=(5, 30)
                                        )
                                        if res_ret.status_code == 200:
                                            invalidate_data_cache()
                                            st.toast("✅ Reparto devuelto a Revisión exitosamente.")
                                            st.rerun()
                                        else:
                                            st.error(extract_api_error(res_ret, "Error al devolver a revisión."))
                                    except Exception as ex:
                                        st.error(f"Error de conexión: {ex}")

                    # List and view PDF files directly in web (cached 30s)
                    st.markdown("##### 📄 Documentos Digitalizados (Acceso Web)")
                    try:
                        pdf_list = fetch_reparto_files(API_URL, reparto_sel['id'])
                        if not pdf_list:
                            st.info("Los documentos aún no aparecen en la unidad espejo (`Q:\\` / `O:\\`). Si se digitalizó recién, aguardá unos minutos a que sincronice el espejo.")
                        else:
                            for pdf_f in pdf_list:
                                file_url = f"{API_URL}/api/repartos/{reparto_sel['id']}/files/{quote(pdf_f['name'])}"
                                c_f1, c_f2 = st.columns([3, 1])
                                with c_f1:
                                    icon_p = "📋" if pdf_f.get("is_hoja") else "📄"
                                    st.markdown(f"{icon_p} **{pdf_f['name']}** <span style='color: #888; font-size: 0.8rem;'>({pdf_f['size_kb']} KB)</span>", unsafe_allow_html=True)
                                with c_f2:
                                    st.markdown(
                                        f"<a href='{file_url}' target='_blank' style='display: inline-block; width: 100%; text-align: center; background-color: #2563eb; color: white; padding: 4px 8px; border-radius: 4px; text-decoration: none; font-size: 0.85rem; font-weight: bold;'>👁️ Ver PDF</a>",
                                        unsafe_allow_html=True
                                    )
                    except Exception as e_f:
                        st.error(f"Error al listar PDFs: {e_f}")

# ----------------- METRICS & AUDIT TAB (ADMIN & OPERATOR) -----------------
elif active_tab == "metricas":
    render_metrics_tab(current_user, API_URL)

# ----------------- OPERATOR MANAGEMENT TAB (ADMIN ONLY) -----------------
elif active_tab == "operadores":
    if is_admin:
        st.markdown("### 👥 Administración de Operadores de Escáner")
        st.markdown("Administra los usuarios autorizados para operar los puestos de digitalización y monitorea su productividad.")
        
        col_new_user, col_list_users = st.columns([1, 2])
        
        # New Operator Form
        with col_new_user:
            with st.container(border=True):
                st.markdown("##### ➕ Alta de Nuevo Operador")
                with st.form("new_operator_form", clear_on_submit=True):
                    new_legajo = st.text_input("Número de Usuario / Legajo:", placeholder="Ej. 1102")
                    new_nombre = st.text_input("Nombre y Apellido:", placeholder="Ej. Lucas")
                    new_pwd = st.text_input("DNI / Contraseña Inicial:", type="password", placeholder="Ej. 41234567")
                    new_rol = st.selectbox("Rol del Usuario:", options=["OPERADOR", "ADMIN"], index=0)
                    
                    submit_user = st.form_submit_button("Crear Operador", use_container_width=True)
                    if submit_user:
                        if not new_legajo.strip() or not new_nombre.strip() or not new_pwd.strip():
                            st.error("Por favor completa todos los campos del nuevo operador.")
                        else:
                            try:
                                r_create = get_http_session().post(
                                    f"{API_URL}/api/auth/users/create",
                                    json={
                                        "legajo": new_legajo.strip(),
                                        "nombre": new_nombre.strip(),
                                        "password": new_pwd.strip(),
                                        "rol": new_rol
                                    },
                                    timeout=(5, 15)
                                )
                                if r_create.status_code == 200:
                                    invalidate_data_cache()
                                    st.success(f"¡Operador {new_legajo} ({new_nombre}) creado con éxito!")
                                    st.rerun()
                                else:
                                    st.error(extract_api_error(r_create, "Error al crear operador."))
                            except Exception as ex:
                                st.error(f"Error de conexión: {ex}")
                                
        # Operator List & Productivity (cached 30s)
        with col_list_users:
            st.markdown("##### 📋 Operadores Registrados")
            try:
                users_data = fetch_users(API_URL)
                for u in users_data:
                    with st.container(border=True):
                        c_u1, c_u2, c_u3 = st.columns([2, 2, 2])
                        with c_u1:
                            estado_icon = "🟢 Activo" if u["activo"] else "🔴 Inactivo"
                            st.markdown(f"**Legajo `{u['legajo']}`** ({u['nombre']})")
                            st.markdown(f"Rol: `{u['rol']}` &nbsp;|&nbsp; {estado_icon}")
                        with c_u2:
                            st.markdown(f"📁 Repartos: **{u.get('total_repartos', 0)}**")
                        with c_u3:
                            with st.popover("⚙️ Acciones"):
                                st.markdown(f"**Opciones para {u['legajo']}**")
                                is_self = (u["id"] == current_user["id"])
                                active_admins_count = sum(
                                    1 for usr in users_data
                                    if usr.get("activo") and (usr.get("rol") or "").upper() == "ADMIN"
                                )
                                is_last_active_admin = (
                                    u["activo"]
                                    and (u.get("rol") or "").upper() == "ADMIN"
                                    and active_admins_count <= 1
                                )
                                # Toggle active (protected against self-deactivation & last admin lockout)
                                toggle_label = "Desactivar Usuario" if u["activo"] else "Activar Usuario"
                                toggle_disabled = (u["activo"] and (is_self or is_last_active_admin))
                                if is_self:
                                    st.caption("🔒 Tu sesión activa (no puedes desactivarte).")
                                elif is_last_active_admin:
                                    st.caption("🔒 Único Administrador activo del sistema.")
                                if st.button(toggle_label, key=f"tgl_{u['id']}", disabled=toggle_disabled, use_container_width=True):
                                    try:
                                        r_tgl = get_http_session().post(
                                            f"{API_URL}/api/auth/users/{u['id']}/toggle",
                                            params={"actor_user_id": current_user["id"]},
                                            timeout=(5, 15)
                                        )
                                        if r_tgl.status_code == 200:
                                            invalidate_data_cache()
                                            st.toast(f"Estado actualizado para {u['legajo']}.")
                                            st.rerun()
                                        else:
                                            st.error(extract_api_error(r_tgl, "No se pudo cambiar el estado."))
                                    except Exception as ex_t:
                                        st.error(f"Error de conexión: {ex_t}")
                                
                                # Reset password / DNI
                                st.markdown("---")
                                st.markdown("##### Restablecer Clave (DNI)")
                                reset_pwd_input = st.text_input("Nueva Clave / DNI:", type="password", key=f"rst_p_{u['id']}")
                                if st.button("Guardar Clave", key=f"btn_rst_{u['id']}", use_container_width=True):
                                    if not reset_pwd_input.strip():
                                        st.warning("Ingresa una nueva contraseña antes de guardar.")
                                    else:
                                        try:
                                            r_rst = get_http_session().post(
                                                f"{API_URL}/api/auth/users/{u['id']}/reset-password",
                                                json={"password_nueva": reset_pwd_input.strip()},
                                                timeout=(5, 15)
                                            )
                                            if r_rst.status_code == 200:
                                                st.toast(f"Clave restablecida para {u['legajo']}.")
                                                st.rerun()
                                            else:
                                                st.error(extract_api_error(r_rst, "Error al restablecer."))
                                        except Exception as ex_r:
                                            st.error(f"Error de conexión: {ex_r}")
            except Exception as ex:
                st.error(f"Error al conectar con la API: {ex}")
