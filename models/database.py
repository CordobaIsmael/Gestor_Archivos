from sqlalchemy import Column, Integer, String, Date, DateTime, ForeignKey, Boolean
from sqlalchemy.orm import declarative_base
from datetime import datetime

Base = declarative_base()

class Usuario(Base):
    __tablename__ = 'usuarios'

    id = Column(Integer, primary_key=True, autoincrement=True)
    legajo = Column(String(50), unique=True, nullable=False, index=True) # e.g. "1101"
    nombre = Column(String(100), nullable=False)                         # e.g. "Ismael"
    password_hash = Column(String(255), nullable=False)                  # Hash of DNI / password
    rol = Column(String(20), nullable=False, default="OPERADOR")          # "ADMIN", "OPERADOR"
    activo = Column(Boolean, default=True)
    fecha_creacion = Column(DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "legajo": self.legajo,
            "nombre": self.nombre,
            "rol": self.rol,
            "activo": self.activo,
            "fecha_creacion": self.fecha_creacion.isoformat() if self.fecha_creacion else None
        }

def clean_comma_separated_items(val: str) -> str:
    """Removes duplicate comma-separated items while preserving order."""
    if not val:
        return None
    items = [x.strip() for x in str(val).split(",") if x.strip()]
    return ",".join(dict.fromkeys(items)) if items else None

class Reparto(Base):
    __tablename__ = 'repartos'

    id = Column(Integer, primary_key=True, autoincrement=True)
    empresa = Column(String(100), nullable=False) # e.g., INTERPROVINCIAL, OTAPEYA
    sucursal = Column(String(50), nullable=True)   # e.g., BB, NQN, CF, MDP
    nro_reparto = Column(String(50), nullable=True) # e.g., 138232
    fecha = Column(Date, nullable=True)            # Date of the reparto
    
    ruta_original = Column(String(500), nullable=False) # Original path in Entrada/
    ruta_nueva = Column(String(500), nullable=True)     # Master organized path in A:\AD_... or Revision/
    ruta_espejo = Column(String(500), nullable=True)    # Mirror query path in Q:\ or O:\
    estado = Column(String(50), nullable=False)          # 'ORGANIZADO', 'EN_REVISION'
    fecha_procesamiento = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    guias_encontradas = Column(String(2000), nullable=True)
    guias_faltantes = Column(String(2000), nullable=True)
    guias_no_entregadas = Column(String(2000), nullable=True)
    resolucion_guias_faltantes = Column(String(4000), nullable=True)
    guias_sin_firma = Column(String(2000), nullable=True)
    resolucion_guias_sin_firma = Column(String(4000), nullable=True)
    es_duplicado = Column(Boolean, default=False)
    motivo_revision = Column(String(500), nullable=True)

    # Cancellation / Soft Delete
    fecha_anulacion = Column(DateTime, nullable=True)
    usuario_anulacion = Column(String(50), nullable=True)
    motivo_anulacion = Column(String(500), nullable=True)

    # Operator / User attribution
    usuario_id = Column(Integer, ForeignKey('usuarios.id'), nullable=True)
    usuario_legajo = Column(String(50), nullable=True)
    cantidad_paginas = Column(Integer, nullable=True, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "empresa": self.empresa,
            "sucursal": self.sucursal,
            "nro_reparto": self.nro_reparto,
            "fecha": self.fecha.isoformat() if self.fecha else None,
            "ruta_original": self.ruta_original,
            "ruta_nueva": self.ruta_nueva,
            "ruta_espejo": self.ruta_espejo,
            "estado": self.estado,
            "guias_encontradas": clean_comma_separated_items(self.guias_encontradas),
            "guias_faltantes": clean_comma_separated_items(self.guias_faltantes),
            "guias_no_entregadas": clean_comma_separated_items(self.guias_no_entregadas),
            "resolucion_guias_faltantes": self.resolucion_guias_faltantes,
            "guias_sin_firma": clean_comma_separated_items(self.guias_sin_firma),
            "resolucion_guias_sin_firma": self.resolucion_guias_sin_firma,
            "es_duplicado": self.es_duplicado or False,
            "motivo_revision": self.motivo_revision,
            "fecha_anulacion": self.fecha_anulacion.isoformat() if self.fecha_anulacion else None,
            "usuario_anulacion": self.usuario_anulacion,
            "motivo_anulacion": self.motivo_anulacion,
            "usuario_id": self.usuario_id,
            "usuario_legajo": self.usuario_legajo,
            "cantidad_paginas": self.cantidad_paginas or 0,
            "fecha_procesamiento": self.fecha_procesamiento.isoformat() if self.fecha_procesamiento else None
        }
