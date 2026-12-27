from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import sessionmaker, Session
from config.settings import settings, is_network_server_available
from models.database import Base
from pathlib import Path
import time

# Determine effective DATABASE_URL
db_url = settings.DATABASE_URL
using_local_fallback = False
if settings.STORAGE_SERVER_IP in db_url:
    # If central storage server is offline on this network, fallback to local workspace database
    if not is_network_server_available(settings.STORAGE_SERVER_IP):
        fallback_path = settings.BASE_DIR / "gestor_archivos.db"
        print(f"Note: Storage server {settings.STORAGE_SERVER_IP} is offline. Using local database: {fallback_path}")
        db_url = f"sqlite:///{fallback_path.as_posix()}"
        using_local_fallback = True
elif db_url.startswith("sqlite:///"):
    db_file_str = db_url.replace("sqlite:///", "")
    target_path = Path(db_file_str)
    # If target is on a Windows drive that is not mounted on this PC, fallback to local workspace
    if target_path.drive and not Path(f"{target_path.drive}/").exists():
        fallback_path = settings.BASE_DIR / "gestor_archivos.db"
        print(f"Note: Target database drive {target_path.drive} is not mounted. Using local database: {fallback_path}")
        db_url = f"sqlite:///{fallback_path.as_posix()}"
        using_local_fallback = True

# Determine connect_args based on DB type (SQLite needs check_same_thread=False and timeout for network drives)
connect_args = {}
engine_kwargs = {}
if db_url.startswith("sqlite"):
    connect_args["check_same_thread"] = False
    connect_args["timeout"] = 30
    is_shared_sqlite = (not using_local_fallback) and (
        settings.STORAGE_SERVER_IP in db_url
        or db_url.startswith("sqlite://///")
        or "BASE_GESTOR_ARCHIVOS" in db_url.upper()
    )
    if is_shared_sqlite:
        # Release Windows SMB / shared-drive file handles immediately after each session
        # instead of holding idle pooled connections across multiple PCs.
        engine_kwargs["poolclass"] = NullPool
    else:
        engine_kwargs["pool_pre_ping"] = True

engine = create_engine(
    db_url,
    connect_args=connect_args,
    **engine_kwargs
)

if db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _configure_sqlite_connection(dbapi_conn, connection_record):
        cursor = dbapi_conn.cursor()
        try:
            # ONLY per-connection, non-locking PRAGMAs here.
            # Never run PRAGMA journal_mode on connect: it acquires an exclusive file lock
            # and fails with 'database is locked' on multi-PC SMB shares.
            cursor.execute("PRAGMA busy_timeout = 30000")
            cursor.execute("PRAGMA foreign_keys = ON")
        except Exception:
            pass
        finally:
            cursor.close()


def commit_with_retry(db: Session, max_retries: int = 4, base_delay: float = 0.25):
    """Commits a SQLAlchemy session with exponential backoff retries on SQLite lock contention."""
    from sqlalchemy.exc import OperationalError
    for attempt in range(max_retries):
        try:
            db.commit()
            return
        except OperationalError as e:
            err_msg = str(e).lower()
            if ("locked" in err_msg or "busy" in err_msg) and attempt < max_retries - 1:
                time.sleep(base_delay * (2 ** attempt))
                continue
            raise

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db():
    """Create all tables in the database."""
    from sqlalchemy import text

    # Best-effort: if a shared SQLite DB was previously left in WAL mode, revert to DELETE
    # once at startup (never on every connection, and never fail startup if busy).
    if db_url.startswith("sqlite"):
        try:
            with engine.connect() as conn:
                cur_mode = (conn.execute(text("PRAGMA journal_mode")).scalar() or "").lower()
                if cur_mode == "wal":
                    conn.execute(text("PRAGMA journal_mode = DELETE"))
        except Exception as e:
            print(f"Note: Could not check/change SQLite journal_mode (DB busy, continuing): {e}")

    Base.metadata.create_all(bind=engine)
    
    # Try adding columns to existing repartos table (schema migrations)
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN guias_encontradas VARCHAR(2000)"))
            print("Added guias_encontradas column (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN guias_faltantes VARCHAR(2000)"))
            print("Added guias_faltantes column (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN guias_no_entregadas VARCHAR(2000)"))
            print("Added guias_no_entregadas column (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN resolucion_guias_faltantes VARCHAR(4000)"))
            print("Added resolucion_guias_faltantes column (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN guias_sin_firma VARCHAR(2000)"))
            print("Added guias_sin_firma column (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN usuario_id INTEGER"))
            print("Added usuario_id column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN usuario_legajo VARCHAR(50)"))
            print("Added usuario_legajo column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN es_duplicado BOOLEAN DEFAULT 0"))
            print("Added es_duplicado column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN motivo_revision VARCHAR(500)"))
            print("Added motivo_revision column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN ruta_espejo VARCHAR(500)"))
            print("Added ruta_espejo column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN fecha_anulacion DATETIME"))
            print("Added fecha_anulacion column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN usuario_anulacion VARCHAR(50)"))
            print("Added usuario_anulacion column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN motivo_anulacion VARCHAR(500)"))
            print("Added motivo_anulacion column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN resolucion_guias_sin_firma VARCHAR(4000)"))
            print("Added resolucion_guias_sin_firma column to repartos (migration).")
    except Exception:
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE repartos ADD COLUMN cantidad_paginas INTEGER DEFAULT 0"))
            print("Added cantidad_paginas column to repartos (migration).")
    except Exception:
        pass

    # Performance indexes for frequent queries (metrics, duplicates, faltantes, operator stats)
    index_ddls = [
        "CREATE INDEX IF NOT EXISTS ix_repartos_estado_fecha_proc ON repartos (estado, fecha_procesamiento)",
        "CREATE INDEX IF NOT EXISTS ix_repartos_emp_suc_nro_est ON repartos (empresa, sucursal, nro_reparto, estado)",
        "CREATE INDEX IF NOT EXISTS ix_repartos_usuario_id ON repartos (usuario_id)",
        "CREATE INDEX IF NOT EXISTS ix_repartos_usuario_legajo ON repartos (usuario_legajo)",
    ]
    for ddl in index_ddls:
        try:
            with engine.begin() as conn:
                conn.execute(text(ddl))
        except Exception:
            pass

    # Bootstrap default admin user 1101 if not exists
    from models.database import Usuario
    import hashlib
    with SessionLocal() as db_session:
        admin_user = db_session.query(Usuario).filter(Usuario.legajo == "1101").first()
        if not admin_user:
            # Default password for 1101 is '1101'
            pwd_hash = hashlib.sha256("1101".encode('utf-8')).hexdigest()
            admin_user = Usuario(
                legajo="1101",
                nombre="Administrador",
                password_hash=pwd_hash,
                rol="ADMIN",
                activo=True
            )
            db_session.add(admin_user)
            db_session.commit()
            print("Bootstrap: Initial admin user (1101) created successfully.")
        
    print("Database tables initialized successfully.")

def get_db():
    """Database session generator (dependency injection)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
