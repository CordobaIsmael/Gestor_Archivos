import re
import shutil
from pathlib import Path
import os
from datetime import date
from typing import Optional, List
from config.settings import settings

def normalize_unc_path(path_str: str) -> str:
    r"""
    Normalizes slashes and repairs malformed UNC paths that lost a leading backslash
    (e.g. '\192.168.0.99\ad_interprovincial_red\...' -> '\\192.168.0.99\ad_interprovincial_red\...').
    """
    if not path_str:
        return path_str
    p = path_str.strip().replace("/", "\\")
    # If it starts with a single backslash followed by an IPv4 address, restore the missing '\'
    if re.match(r"^\\(?!\\)\d{1,3}(?:\.\d{1,3}){3}\\", p):
        p = "\\" + p
    return p

SUCURSAL_NAMES = {
    "MP": "MAR_DEL_PLATA",
    "MDP": "MAR_DEL_PLATA",
    "TA": "TRES_ARROYOS",
    "AR": "TRES_ARROYOS",
    "CO": "CORDOBA",
    "COR": "CORDOBA",
    "CBA": "CORDOBA",
    "OL": "OLAVARRIA",
    "OLA": "OLAVARRIA",
    "VR": "VILLA_REGINA",
    "RE": "VILLA_REGINA",
    "REG": "VILLA_REGINA",
    "RC": "RIO_COLORADO",
    "CH": "CHOELE_CHOEL",
    "BB": "BAHIA_BLANCA",
    "NQ": "NEUQUEN",
    "NQN": "NEUQUEN",
    "CF": "CAPITAL_FEDERAL",
    "RO": "ROSARIO",
    "ROS": "ROSARIO",
    "AZ": "AZUL",
    "TD": "TANDIL",
    "TAN": "TANDIL",
    "GR": "GENERAL_ROCA",
    "ROC": "GENERAL_ROCA",
    "CC": "BAHIA_BLANCA",
    "BA": "CAPITAL_FEDERAL"
}

MONTH_NAMES = {
    1: "ENERO",
    2: "FEBRERO",
    3: "MARZO",
    4: "ABRIL",
    5: "MAYO",
    6: "JUNIO",
    7: "JULIO",
    8: "AGOSTO",
    9: "SEPTIEMBRE",
    10: "OCTUBRE",
    11: "NOVIEMBRE",
    12: "DICIEMBRE"
}

def get_organized_path(empresa: str, fecha: date, sucursal: str, nro_reparto: str, base_salida: Path = None) -> Path:
    r"""
    Constructs the organized hierarchical path for a reparto:
    - INTERPROVINCIAL -> A:\AD_INTERPROVINCIAL / Year / Sucursal_Name / Month / Day / Sucursal_NroReparto
    - OTAPEYA -> A:\AD_OTAPEYA / Year / Sucursal_Name / Month / Day / Sucursal_NroReparto
    """
    empresa_str = empresa.upper().strip()
    
    if base_salida is not None:
        target_base = base_salida
    elif empresa_str == "INTERPROVINCIAL":
        target_base = settings.DIR_INTERPROVINCIAL
    elif empresa_str == "OTAPEYA":
        target_base = settings.DIR_OTAPEYA
    else:
        target_base = Path(settings.SALIDA) / empresa_str
        
    year_str = str(fecha.year)
    
    # Map sucursal code to full name with underscores
    suc_code = sucursal.upper().strip()
    
    # Enforce Otapeya sucursal rules: Bahia Blanca is CC, Capital Federal is BA
    if empresa_str == "OTAPEYA":
        if suc_code == "BB":
            suc_code = "CC"
        elif suc_code == "CF":
            suc_code = "BA"

    raw_suc_name = SUCURSAL_NAMES.get(suc_code, suc_code) # fallback to code if not in mapping

    # Check if storage has alternative folder naming for Casa Central or Buenos Aires
    if empresa_str == "OTAPEYA":
        if suc_code == "CC":
            try:
                if (target_base / year_str / "CASA_CENTRAL").exists():
                    raw_suc_name = "CASA_CENTRAL"
            except Exception:
                pass
        elif suc_code == "BA":
            try:
                if (target_base / year_str / "BUENOS_AIRES").exists():
                    raw_suc_name = "BUENOS_AIRES"
            except Exception:
                pass

    sucursal_name = raw_suc_name.replace(" ", "_")
    
    # Map month number to name in Spanish
    month_name = MONTH_NAMES.get(fecha.month, "DESCONOCIDO")
    
    day_str = f"{fecha.day:02d}"
    
    folder_name = f"{suc_code}_{nro_reparto}"
    
    return target_base / year_str / sucursal_name / month_name / day_str / folder_name


def generate_safe_dest_path(dest_path: Path) -> Path:
    """
    If the destination folder already exists, appends _1, _2, etc. to prevent overwrites.
    """
    if not dest_path.exists():
        return dest_path
    
    parent = dest_path.parent
    name = dest_path.name
    
    counter = 1
    new_dest = parent / f"{name}_{counter}"
    while new_dest.exists():
        counter += 1
        new_dest = parent / f"{name}_{counter}"
        
    return new_dest

def move_directory(src_dir: Path, dest_dir: Path) -> Path:
    """
    Moves a directory from src_dir to dest_dir safely.
    Creates parent directories if needed, and handles existing directories.
    Returns the final Path where it was moved.
    """
    if not src_dir.exists():
        raise FileNotFoundError(f"Source directory does not exist: {src_dir}")
        
    # Generate safe path to avoid overwriting existing folders
    safe_dest = generate_safe_dest_path(dest_dir)
    
    # Ensure target parent directory exists
    safe_dest.parent.mkdir(parents=True, exist_ok=True)
    
    # Move directory
    shutil.move(str(src_dir), str(safe_dest))
    return safe_dest


def _match_path_prefix(path_norm: str, prefix: str) -> Optional[str]:
    """
    Matches `path_norm` against `prefix` (case-insensitive) only on exact match
    or at a Windows path separator boundary ('\\').
    Returns the relative remainder (without leading '\\') if matched, else None.
    """
    p_upper = path_norm.upper()
    pref_clean = prefix.rstrip("\\").upper()
    if p_upper == pref_clean:
        return ""
    if p_upper.startswith(pref_clean + "\\"):
        return path_norm[len(pref_clean) + 1:]
    return None


def _get_known_server_hosts(server_ip: str = None) -> List[str]:
    """Returns deduplicated storage server host IPs (configured first, legacy fallback second)."""
    hosts = []
    for h in [server_ip, getattr(settings, "STORAGE_SERVER_IP", None), "192.168.0.99"]:
        if h and h not in hosts:
            hosts.append(h)
    return hosts


def get_mirror_path(path_str: str, server_ip: str = None) -> str:
    r"""
    Translates a physical storage path (from ANY host/IP or drive A:\) to the corresponding
    read-only mirror query path:
    - \\<any_host>\ad_interprovincial_red\2026\... or A:\AD_INTERPROVINCIAL\2026\... -> Q:\2026\...
    - \\<any_host>\ad_otapeya_red\2026\... or A:\AD_OTAPEYA\2026\...                 -> O:\2026\...
    """
    if not path_str:
        return path_str

    p_norm = normalize_unc_path(path_str)

    # Match ANY UNC server host/IP pointing to Interprovincial or Otapeya shares
    m_unc = re.match(r"^\\\\[^\\]+\\([^\\]+)(?:\\(.*))?$", p_norm, re.IGNORECASE)
    if m_unc:
        share = m_unc.group(1).upper()
        rel = (m_unc.group(2) or "").lstrip("\\")
        if share in ("AD_INTERPROVINCIAL_RED", "AD_INTERPROVINCIAL"):
            return f"Q:\\{rel}" if rel else "Q:\\"
        if share in ("AD_OTAPEYA_RED", "AD_OTAPEYA"):
            return f"O:\\{rel}" if rel else "O:\\"

    # Local drive A:\ or Q:\AD_INTERPROVINCIAL -> Q:\
    for prefix in [r"A:\AD_INTERPROVINCIAL_RED", r"A:\AD_INTERPROVINCIAL", r"Q:\AD_INTERPROVINCIAL"]:
        rel = _match_path_prefix(p_norm, prefix)
        if rel is not None:
            return f"Q:\\{rel}" if rel else "Q:\\"

    # Local drive A:\ or O:\AD_OTAPEYA -> O:\
    for prefix in [r"A:\AD_OTAPEYA_RED", r"A:\AD_OTAPEYA", r"O:\AD_OTAPEYA"]:
        rel = _match_path_prefix(p_norm, prefix)
        if rel is not None:
            return f"O:\\{rel}" if rel else "O:\\"

    # If already Q:\... or O:\...
    if _match_path_prefix(p_norm, "Q:") is not None or _match_path_prefix(p_norm, "O:") is not None:
        return p_norm

    return p_norm


def get_mirror_candidate_paths(folder_str: str, allow_network_unc: bool = False) -> List[Path]:
    r"""
    Returns consultation candidate paths for an ORGANIZADO reparto:
    - On the Host PC (allow_network_unc=False): STRICTLY mirror drives (Q:\ or O:\) — NEVER A:\ and NEVER IP.
    - On Network PCs (allow_network_unc=True): mirror drives (Q:\ or O:\) first, then IP network shares
      (\\192.168.0.99\ad_interprovincial_red\... / \\192.168.0.99\ad_otapeya_red\...) — NEVER A:\.
    """
    if not folder_str:
        return []

    norm = normalize_unc_path(folder_str)
    mirror_p = get_mirror_path(norm)
    seen = set()
    candidates: List[Path] = []

    def add_cand(p_str: Optional[str]):
        if not p_str:
            return
        cleaned = normalize_unc_path(p_str)
        key = cleaned.upper()
        if key not in seen:
            seen.add(key)
            candidates.append(Path(cleaned))

    rel_q = _match_path_prefix(mirror_p, "Q:")
    rel_o = _match_path_prefix(mirror_p, "O:")

    if rel_q is not None:
        add_cand(mirror_p)
        if rel_q and not rel_q.upper().startswith("AD_INTERPROVINCIAL"):
            add_cand(f"Q:\\AD_INTERPROVINCIAL\\{rel_q}")
    elif rel_o is not None:
        add_cand(mirror_p)
        if rel_o and not rel_o.upper().startswith("AD_OTAPEYA"):
            add_cand(f"O:\\AD_OTAPEYA\\{rel_o}")
    else:
        # Non-storage path (e.g. local workspace Salida/ in dev mode) — never allow A:\
        if _match_path_prefix(norm, "A:") is None:
            add_cand(norm)

    if allow_network_unc:
        unc = get_network_unc_path(norm)
        if unc and unc.startswith(r"\\"):
            add_cand(unc)
            unc_upper = unc.upper()
            if r"\AD_INTERPROVINCIAL_RED" in unc_upper:
                idx = unc_upper.find(r"\AD_INTERPROVINCIAL_RED")
                add_cand(unc[:idx] + r"\AD_INTERPROVINCIAL" + unc[idx + len(r"\AD_INTERPROVINCIAL_RED"):])
            elif r"\AD_OTAPEYA_RED" in unc_upper:
                idx = unc_upper.find(r"\AD_OTAPEYA_RED")
                add_cand(unc[:idx] + r"\AD_OTAPEYA" + unc[idx + len(r"\AD_OTAPEYA_RED"):])

    return candidates


def resolve_query_folder(folder_str: str) -> Optional[Path]:
    r"""
    Resolves an ORGANIZADO reparto folder for read-only consultation:
    - Host PC (has drive A:\): ONLY checks mirror drives (Q:\ or O:\), NEVER A:\ and NEVER IP.
    - Network PC (non-host): checks mirror drives (Q:\ or O:\) and IP network shares (\\192.168.0.99\ad_*_red),
      NEVER A:\.
    """
    is_host = _has_local_a_drive()
    for cand in get_mirror_candidate_paths(folder_str, allow_network_unc=(not is_host)):
        try:
            if cand.exists() and cand.is_dir():
                return cand
        except Exception:
            continue
    return None


def resolve_mirror_query_folder(folder_str: str) -> Optional[Path]:
    """Backwards-compatible alias for resolve_query_folder."""
    return resolve_query_folder(folder_str)


def get_network_unc_path(path_str: str, server_ip: str = None) -> str:
    r"""
    Converts a local or mirror drive path into a standard Windows SMB network share path (UNC):
    - Q:\... or A:\AD_INTERPROVINCIAL\... -> \\<host>\ad_interprovincial_red\...
    - O:\... or A:\AD_OTAPEYA\...         -> \\<host>\ad_otapeya_red\...
    - A:\BASE_GESTOR_ARCHIVOS\...         -> \\<host>\base_gestor_archivos\...
    """
    if not path_str:
        return path_str

    p_norm = normalize_unc_path(path_str)

    # If it is already a network share path, return directly
    if p_norm.startswith(r"\\"):
        return p_norm

    host = server_ip or getattr(settings, "STORAGE_SERVER_IP", "192.168.0.99")

    # Interprovincial:
    for prefix in [r"A:\AD_INTERPROVINCIAL", r"Q:\AD_INTERPROVINCIAL", "Q:"]:
        rel = _match_path_prefix(p_norm, prefix)
        if rel is not None:
            return f"\\\\{host}\\ad_interprovincial_red" + (f"\\{rel}" if rel else "")

    # Otapeya:
    for prefix in [r"A:\AD_OTAPEYA", r"O:\AD_OTAPEYA", "O:"]:
        rel = _match_path_prefix(p_norm, prefix)
        if rel is not None:
            return f"\\\\{host}\\ad_otapeya_red" + (f"\\{rel}" if rel else "")

    # Base de datos / Revision compartida:
    rel = _match_path_prefix(p_norm, r"A:\BASE_GESTOR_ARCHIVOS")
    if rel is not None:
        return f"\\\\{host}\\base_gestor_archivos" + (f"\\{rel}" if rel else "")

    return p_norm


def get_local_server_path(path_str: str, server_ip: str = None) -> str:
    r"""
    Translates a UNC (from any host/IP) or mirror path back to the physical local drive A:\ on the local server:
    - \\<any_host>\ad_interprovincial_red\... -> A:\AD_INTERPROVINCIAL\...
    - \\<any_host>\ad_interprovincial\...     -> A:\AD_INTERPROVINCIAL\...
    - \\<any_host>\ad_otapeya_red\...         -> A:\AD_OTAPEYA\...
    - \\<any_host>\ad_otapeya\...             -> A:\AD_OTAPEYA\...
    - \\<any_host>\base_gestor_archivos\...   -> A:\BASE_GESTOR_ARCHIVOS\...
    - Q:\...                                  -> A:\AD_INTERPROVINCIAL\...
    - O:\...                                  -> A:\AD_OTAPEYA\...
    """
    if not path_str:
        return path_str
    p_norm = normalize_unc_path(path_str)

    # Match ANY UNC server host/IP pointing to our known shares
    m_unc = re.match(r"^\\\\[^\\]+\\([^\\]+)(?:\\(.*))?$", p_norm, re.IGNORECASE)
    if m_unc:
        share = m_unc.group(1).upper()
        rel = (m_unc.group(2) or "").lstrip("\\")
        if share in ("AD_INTERPROVINCIAL_RED", "AD_INTERPROVINCIAL"):
            return r"A:\AD_INTERPROVINCIAL" + (f"\\{rel}" if rel else "")
        if share in ("AD_OTAPEYA_RED", "AD_OTAPEYA"):
            return r"A:\AD_OTAPEYA" + (f"\\{rel}" if rel else "")
        if share == "BASE_GESTOR_ARCHIVOS":
            return r"A:\BASE_GESTOR_ARCHIVOS" + (f"\\{rel}" if rel else "")

    # Mirror drives Q:\ and O:\
    for prefix in [r"Q:\AD_INTERPROVINCIAL", "Q:"]:
        rel = _match_path_prefix(p_norm, prefix)
        if rel is not None:
            return r"A:\AD_INTERPROVINCIAL" + (f"\\{rel}" if rel else "")

    for prefix in [r"O:\AD_OTAPEYA", "O:"]:
        rel = _match_path_prefix(p_norm, prefix)
        if rel is not None:
            return r"A:\AD_OTAPEYA" + (f"\\{rel}" if rel else "")

    return p_norm


def get_local_server_alt_paths(path_str: str) -> List[str]:
    r"""
    Returns alternate direct local A:\ paths (e.g. A:\AD_INTERPROVINCIAL_RED\... if the share
    maps to a _RED folder on disk instead of A:\AD_INTERPROVINCIAL\...).
    """
    local_primary = get_local_server_path(path_str)
    if not local_primary:
        return []
    alts: List[str] = []
    rel_inter = _match_path_prefix(local_primary, r"A:\AD_INTERPROVINCIAL")
    if rel_inter is not None:
        alts.append(r"A:\AD_INTERPROVINCIAL_RED" + (f"\\{rel_inter}" if rel_inter else ""))
    rel_ota = _match_path_prefix(local_primary, r"A:\AD_OTAPEYA")
    if rel_ota is not None:
        alts.append(r"A:\AD_OTAPEYA_RED" + (f"\\{rel_ota}" if rel_ota else ""))
    return alts


def _has_local_a_drive() -> bool:
    try:
        return bool(getattr(settings, "IS_LOCAL_SERVER", False)) or Path("A:/").exists()
    except Exception:
        return bool(getattr(settings, "IS_LOCAL_SERVER", False))


def get_candidate_folder_paths(folder_str: str, estado: str = "ORGANIZADO") -> List[Path]:
    r"""
    Builds an ordered, deduplicated list of candidate physical paths to check for a reparto.
    - On the local server (with drive A:\):
      1. Mirror path (Q:\ or O:\) when ORGANIZADO
      2. Direct local drive path (A:\AD_INTERPROVINCIAL\..., A:\AD_OTAPEYA\..., A:\BASE_GESTOR_ARCHIVOS\...)
         + alternate _RED local paths — ALWAYS tried BEFORE network IP paths (\\192.168.0.99\...)
      3. Given path (normalized) & network UNC fallbacks
    - On network terminals:
      1. Mirror path (Q:\ or O:\) when ORGANIZADO
      2. Given physical path (normalized)
      3. Network UNC path (\\<host>\ad_*_red\...) and alternate share (\\<host>\AD_*\...)
      4. Local drive path (A:\...) fallback
    """
    if not folder_str:
        return []

    norm = normalize_unc_path(folder_str)
    seen = set()
    candidates: List[Path] = []

    def add_cand(p_str: Optional[str]):
        if not p_str:
            return
        cleaned = normalize_unc_path(p_str)
        key = cleaned.upper()
        if key not in seen:
            seen.add(key)
            candidates.append(Path(cleaned))

    if estado == "ORGANIZADO":
        mirror_p = get_mirror_path(norm)
        add_cand(mirror_p)
        # Alternate mirror layout if Q:\ or O:\ contains AD_* subfolder
        rel_q = _match_path_prefix(mirror_p, "Q:")
        if rel_q and not rel_q.upper().startswith("AD_INTERPROVINCIAL"):
            add_cand(f"Q:\\AD_INTERPROVINCIAL\\{rel_q}")
        rel_o = _match_path_prefix(mirror_p, "O:")
        if rel_o and not rel_o.upper().startswith("AD_OTAPEYA"):
            add_cand(f"O:\\AD_OTAPEYA\\{rel_o}")

    is_local_host = _has_local_a_drive()
    if is_local_host:
        # On the local server, try direct physical A:\ paths BEFORE any IP/UNC share
        add_cand(get_local_server_path(norm))
        for alt_local in get_local_server_alt_paths(norm):
            add_cand(alt_local)

    add_cand(norm)
    unc = get_network_unc_path(norm)
    add_cand(unc)

    # Alternate UNC share name without '_red' suffix (in case a terminal uses the non-_red share)
    if unc:
        unc_upper = unc.upper()
        if r"\AD_INTERPROVINCIAL_RED" in unc_upper:
            idx = unc_upper.find(r"\AD_INTERPROVINCIAL_RED")
            alt = unc[:idx] + r"\AD_INTERPROVINCIAL" + unc[idx + len(r"\AD_INTERPROVINCIAL_RED"):]
            add_cand(alt)
        elif r"\AD_OTAPEYA_RED" in unc_upper:
            idx = unc_upper.find(r"\AD_OTAPEYA_RED")
            alt = unc[:idx] + r"\AD_OTAPEYA" + unc[idx + len(r"\AD_OTAPEYA_RED"):]
            add_cand(alt)

    if not is_local_host:
        add_cand(get_local_server_path(norm))
        for alt_local in get_local_server_alt_paths(norm):
            add_cand(alt_local)

    return candidates


def resolve_accessible_folder(folder_str: str, estado: str = "ORGANIZADO") -> Optional[Path]:
    r"""
    Finds the first physically accessible directory for a reparto, prioritizing:
    - Mirror drive (Q:\ or O:\) for ORGANIZADO
    - Direct local drive (A:\...) on the local server before IP/UNC paths
    - Network UNC share (\\<host>\...) on network terminals
    """
    for cand in get_candidate_folder_paths(folder_str, estado):
        try:
            if cand.exists() and cand.is_dir():
                return cand
        except Exception:
            continue
            
    return None



