from datetime import datetime, date
from sqlalchemy import (Integer, String, Text, Numeric, Boolean, DateTime, Date, ForeignKey, UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .database import Base

ROLES = ("admin", "sucursal", "gerente", "encargado", "consulta", "director_general", "director_comercial", "supervisor", "ecommerce")
ESTADOS = ("guardada", "rechazada", "autorizada", "aplicada", "vencida")


class Zona(Base):
    __tablename__ = "zonas"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80), unique=True)


class Sucursal(Base):
    __tablename__ = "sucursales"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80), unique=True)
    zona_id: Mapped[int | None] = mapped_column(ForeignKey("zonas.id"), nullable=True)
    activa: Mapped[bool] = mapped_column(Boolean, default=True)


class Usuario(Base):
    __tablename__ = "usuarios"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario: Mapped[str] = mapped_column(String(60), unique=True)
    nombre: Mapped[str] = mapped_column(String(120))
    correo: Mapped[str | None] = mapped_column(String(160), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    rol: Mapped[str] = mapped_column(String(20))
    sucursal_id: Mapped[int | None] = mapped_column(ForeignKey("sucursales.id"), nullable=True)  # sucursal / gerente
    zona_id: Mapped[int | None] = mapped_column(ForeignKey("zonas.id"), nullable=True)  # encargado
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    debe_cambiar: Mapped[bool] = mapped_column(Boolean, default=False)


class Producto(Base):
    __tablename__ = "productos"
    sku: Mapped[str] = mapped_column(String(60), primary_key=True)
    descripcion: Mapped[str] = mapped_column(Text)
    original: Mapped[str | None] = mapped_column(Text, nullable=True)
    grupo: Mapped[str] = mapped_column(String(80))
    familia: Mapped[str] = mapped_column(String(80))
    revisar: Mapped[bool] = mapped_column(Boolean, default=False)
    tipo: Mapped[str] = mapped_column(String(12), default="equipo")  # equipo | accesorio | refaccion
    precio_lista: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)  # IVA incluido
    costo: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)  # SIN IVA


class Margen(Base):
    """Descuento maximo (%) por grupo o familia (familia tiene prioridad)."""
    __tablename__ = "margenes"
    __table_args__ = (UniqueConstraint("tipo", "clave"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(10))  # grupo | familia | general
    clave: Mapped[str] = mapped_column(String(80))
    descuento_max_pct: Mapped[float] = mapped_column(Numeric(5, 2))


class Preautorizado(Base):
    """Descuento preautorizado: si lo pedido cae dentro, la solicitud nace autorizada."""
    __tablename__ = "preautorizados"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    tipo: Mapped[str] = mapped_column(String(10))  # sku | familia | grupo
    clave: Mapped[str] = mapped_column(String(80))
    pct: Mapped[float] = mapped_column(Numeric(5, 2))
    desde: Mapped[date | None] = mapped_column(Date, nullable=True)
    hasta: Mapped[date | None] = mapped_column(Date, nullable=True)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)


class Config(Base):
    """Parametros numericos editables por el admin (semaforo de margen)."""
    __tablename__ = "config"
    clave: Mapped[str] = mapped_column(String(40), primary_key=True)
    valor: Mapped[float] = mapped_column(Numeric(8, 2))


class Contador(Base):
    __tablename__ = "contadores"
    nombre: Mapped[str] = mapped_column(String(30), primary_key=True)
    n: Mapped[int] = mapped_column(Integer, default=0)


class Solicitud(Base):
    __tablename__ = "solicitudes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    folio: Mapped[str] = mapped_column(String(20), unique=True)
    creada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"))
    creada_por: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    cliente: Mapped[str] = mapped_column(String(200))
    telefono: Mapped[str] = mapped_column(String(30))
    correo: Mapped[str | None] = mapped_column(String(160), nullable=True)
    rfc: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ciudad: Mapped[str | None] = mapped_column(String(80), nullable=True)  # en desuso: se reemplazo por cp
    cp: Mapped[str | None] = mapped_column(String(5), nullable=True)
    preautorizada: Mapped[bool] = mapped_column(Boolean, default=False)
    comentario: Mapped[str | None] = mapped_column(Text, nullable=True)
    total: Mapped[float] = mapped_column(Numeric(14, 2))
    descuento_sugerido: Mapped[float] = mapped_column(Numeric(14, 2))
    estado: Mapped[str] = mapped_column(String(15), default="guardada")
    motivo_rechazo: Mapped[str | None] = mapped_column(Text, nullable=True)
    monto_autorizado: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    exceso_confirmado: Mapped[bool] = mapped_column(Boolean, default=False)
    semaforo: Mapped[str | None] = mapped_column(String(10), nullable=True)
    margen_pct: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    limite_monto: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    validada_por: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    validada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    vence_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    aplicada_por: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    aplicada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fecha_aplicacion: Mapped[date | None] = mapped_column(Date, nullable=True)
    folio_r1: Mapped[str | None] = mapped_column(String(60), nullable=True)
    previa_id: Mapped[int | None] = mapped_column(ForeignKey("solicitudes.id"), nullable=True)
    partidas: Mapped[list["Partida"]] = relationship(order_by="Partida.id", lazy="selectin", cascade="all, delete-orphan")


class Partida(Base):
    __tablename__ = "partidas"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    solicitud_id: Mapped[int] = mapped_column(ForeignKey("solicitudes.id"))
    sku: Mapped[str] = mapped_column(String(60))
    descripcion: Mapped[str] = mapped_column(Text)
    cantidad: Mapped[float] = mapped_column(Numeric(12, 2))
    precio: Mapped[float] = mapped_column(Numeric(14, 2))  # unitario, IVA incluido
    grupo: Mapped[str | None] = mapped_column(String(80), nullable=True)
    familia: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tipo: Mapped[str | None] = mapped_column(String(12), nullable=True)


class Bitacora(Base):
    __tablename__ = "bitacora"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    solicitud_id: Mapped[int] = mapped_column(ForeignKey("solicitudes.id"), index=True)
    en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    usuario: Mapped[str] = mapped_column(String(120))
    accion: Mapped[str] = mapped_column(String(40))
    detalle: Mapped[str | None] = mapped_column(Text, nullable=True)


class Almacen(Base):
    """Maestro de almacenes/sucursales (tabla foranea ALMACENES del modelo): codigo SAP -> nombre correcto, supervisor, etc."""
    __tablename__ = "almacenes"
    codigo: Mapped[str] = mapped_column(String(40), primary_key=True)
    nombre: Mapped[str | None] = mapped_column(String(120), nullable=True)
    ciudad: Mapped[str | None] = mapped_column(String(80), nullable=True)
    estado: Mapped[str | None] = mapped_column(String(60), nullable=True)
    supervisor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    estatus: Mapped[str | None] = mapped_column(String(30), nullable=True)
    tipo: Mapped[str | None] = mapped_column(String(40), nullable=True)
    clasificacion: Mapped[str | None] = mapped_column(String(40), nullable=True)


class VentaLinea(Base):
    """Linea de factura del reporte de ventas de SAP (Consulta1). Se reemplaza por documento (DocEntry + serie)."""
    __tablename__ = "ventas_lineas"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fecha: Mapped[date] = mapped_column(Date, index=True)
    almacen: Mapped[str] = mapped_column(String(40), index=True)
    serie: Mapped[str] = mapped_column(String(40))
    doc_entry: Mapped[int] = mapped_column(Integer)
    cod_fact: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cod_cliente: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cliente: Mapped[str | None] = mapped_column(String(160), nullable=True)
    vendedor: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    cod_articulo: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    descripcion: Mapped[str | None] = mapped_column(String(200), nullable=True)
    fabricante: Mapped[str | None] = mapped_column(String(80), nullable=True)
    grupo: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tipo_producto: Mapped[str | None] = mapped_column(String(40), nullable=True)
    maquinaria: Mapped[str | None] = mapped_column(String(1), nullable=True)
    refaccion: Mapped[str | None] = mapped_column(String(1), nullable=True)
    oferta: Mapped[str | None] = mapped_column(String(1), nullable=True)
    ciudad: Mapped[str | None] = mapped_column(String(80), nullable=True)
    estado: Mapped[str | None] = mapped_column(String(40), nullable=True)
    dias_credito: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cantidad: Mapped[float] = mapped_column(Numeric(14, 3))
    precio_total: Mapped[float] = mapped_column(Numeric(16, 4))      # venta de la linea, sin IVA
    precio_descuento: Mapped[float | None] = mapped_column(Numeric(16, 4), nullable=True)
    precio_unitario: Mapped[float | None] = mapped_column(Numeric(16, 4), nullable=True)
    cargado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    cargado_por: Mapped[str | None] = mapped_column(String(60), nullable=True)


class Presupuesto(Base):
    """Presupuesto mensual por sucursal (hoja PRESUPUESTO). `sucursal` = Nombre de almacen del maestro."""
    __tablename__ = "presupuestos"
    __table_args__ = (UniqueConstraint("sucursal", "mes"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sucursal: Mapped[str] = mapped_column(String(80), index=True)
    mes: Mapped[date] = mapped_column(Date, index=True)  # primer dia del mes
    monto: Mapped[float] = mapped_column(Numeric(16, 2))


class MetaVendedor(Base):
    """Meta mensual por vendedor (hoja VENTAS OFFLINE)."""
    __tablename__ = "metas_vendedor"
    __table_args__ = (UniqueConstraint("vendedor", "mes"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendedor: Mapped[str] = mapped_column(String(40), index=True)
    mes: Mapped[date] = mapped_column(Date, index=True)
    monto: Mapped[float] = mapped_column(Numeric(16, 2))


class VentaHistorica(Base):
    """Venta mensual por sucursal de periodos sin detalle de lineas (hoja 'PRESUPUESTO 2025 VS 2026 TIENDA', columna MONTO 25)."""
    __tablename__ = "ventas_historicas"
    __table_args__ = (UniqueConstraint("sucursal", "mes"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sucursal: Mapped[str] = mapped_column(String(80), index=True)
    mes: Mapped[date] = mapped_column(Date, index=True)
    monto: Mapped[float] = mapped_column(Numeric(16, 2))


class SkuInfo(Base):
    """Costo y categoria por SKU para rentabilidad (matriz de productos). Costo SIN IVA. Si el SKU existe en el catalogo de descuentos, tambien se actualiza ahi."""
    __tablename__ = "sku_info"
    sku: Mapped[str] = mapped_column(String(60), primary_key=True)
    costo: Mapped[float | None] = mapped_column(Numeric(16, 4), nullable=True)
    categoria: Mapped[str | None] = mapped_column(String(60), nullable=True)
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
