from datetime import datetime, time
from zoneinfo import ZoneInfo
from decimal import Decimal
from sqlalchemy import select, update, text
from sqlalchemy.ext.asyncio import AsyncSession
from .models import Contador, Margen, Solicitud, Bitacora, Producto

MX = ZoneInfo("America/Mexico_City")


def ahora():
    return datetime.now(MX)


def fin_del_dia(dt: datetime) -> datetime:
    d = dt.astimezone(MX).date()
    return datetime.combine(d, time(23, 59, 59), MX)


async def siguiente_folio(db: AsyncSession) -> str:
    """Consecutivo sin duplicados: el UPDATE bloquea la fila hasta el commit."""
    r = await db.execute(text(
        "INSERT INTO contadores(nombre,n) VALUES('folio',1) "
        "ON CONFLICT (nombre) DO UPDATE SET n = contadores.n + 1 RETURNING n"))
    return f"SDE-{r.scalar_one():04d}"


async def limite_monto(db: AsyncSession, partidas) -> Decimal | None:
    """Monto maximo de descuento segun margenes (familia > grupo > general). None = sin regla."""
    ms = (await db.execute(select(Margen))).scalars().all()
    if not ms:
        return None
    fam = {m.clave: m.descuento_max_pct for m in ms if m.tipo == "familia"}
    gru = {m.clave: m.descuento_max_pct for m in ms if m.tipo == "grupo"}
    gen = next((m.descuento_max_pct for m in ms if m.tipo == "general"), None)
    tot = Decimal(0)
    for p in partidas:
        pct = fam.get(p.familia) if p.familia in fam else gru.get(p.grupo) if p.grupo in gru else gen
        if pct is None:
            return None  # una partida sin regla: no se puede acotar
        tot += Decimal(p.cantidad) * Decimal(p.precio) * Decimal(pct) / 100
    return tot.quantize(Decimal("0.01"))


async def registrar(db: AsyncSession, sid: int, usuario: str, accion: str, detalle: str | None = None):
    db.add(Bitacora(solicitud_id=sid, usuario=usuario, accion=accion, detalle=detalle))


async def vencer(db: AsyncSession) -> int:
    """Autorizadas cuyo dia termino pasan a vencida."""
    r = await db.execute(update(Solicitud).where(Solicitud.estado == "autorizada", Solicitud.vence_en < ahora())
                         .values(estado="vencida").returning(Solicitud.id))
    ids = [x[0] for x in r.all()]
    for i in ids:
        await registrar(db, i, "sistema", "vencida", "No se aplicó el mismo día de la autorización")
    if ids:
        await db.commit()
    return len(ids)
