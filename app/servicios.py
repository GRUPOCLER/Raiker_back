from datetime import datetime, time
from zoneinfo import ZoneInfo
from decimal import Decimal
from sqlalchemy import select, update, text
from sqlalchemy.ext.asyncio import AsyncSession
from .models import Contador, Margen, Solicitud, Bitacora, Producto, Preautorizado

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


async def evaluar_preautorizado(db: AsyncSession, partidas, descuento) -> dict:
    """Monto maximo preautorizado (SKU > familia > grupo, vigentes hoy) y si el descuento pedido cae dentro."""
    hoy = ahora().date()
    reglas = [r for r in (await db.execute(select(Preautorizado).where(Preautorizado.activo))).scalars()
              if (r.desde is None or r.desde <= hoy) and (r.hasta is None or r.hasta >= hoy)]
    def mejor(p):
        for tipo, valor in (("sku", p.sku), ("familia", p.familia), ("grupo", p.grupo)):
            c = [r for r in reglas if r.tipo == tipo and r.clave == valor]
            if c:
                return max(c, key=lambda r: r.pct)
        return None
    maximo, detalle = Decimal(0), []
    for p in partidas:
        r = mejor(p)
        pct = Decimal(r.pct) if r else Decimal(0)
        maximo += Decimal(str(p.cantidad)) * Decimal(str(p.precio)) * pct / 100
        detalle.append({"sku": p.sku, "pct": float(pct), "regla": r.nombre if r else None})
    maximo = maximo.quantize(Decimal("0.01"))
    lim = await limite_monto(db, partidas)
    d = Decimal(str(descuento))
    dentro = maximo > 0 and d <= maximo
    topado = dentro and lim is not None and d > lim
    return {"maximo": float(maximo), "aplica": bool(dentro and not topado), "excede_margen": bool(topado),
            "limite_margen": float(lim) if lim is not None else None, "detalle": detalle}
