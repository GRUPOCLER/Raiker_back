from datetime import datetime, time
from zoneinfo import ZoneInfo
from decimal import Decimal
from sqlalchemy import select, update, text
from sqlalchemy.ext.asyncio import AsyncSession
from .models import Margen, Solicitud, Bitacora, Producto, Preautorizado, Config

# Roles que pueden ver costos, margenes y limites. Sucursal, gerente, encargado y supervisor solo ven el semaforo.
ROLES_MARGEN = ("admin", "consulta", "director_general", "director_comercial")


def ve_margen(u) -> bool:
    return u.rol in ROLES_MARGEN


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


# ---------- semaforo de margen ----------
IVA = 1.16
CONFIG_DEF = {"margen_minimo": 0.0, "margen_recomendado": 10.0}
ORDEN = {"verde": 0, "amarillo": 1, "rojo": 2}


async def config_semaforo(db: AsyncSession) -> dict:
    out = dict(CONFIG_DEF)
    for c in (await db.execute(select(Config))).scalars():
        if c.clave in out:
            out[c.clave] = float(c.valor)
    return out


async def evaluar_semaforo(db: AsyncSession, partidas, porcentaje: float, total, limite) -> dict:
    """Margen de cada partida con el descuento `porcentaje` aplicado.
    Costo sin IVA; precio de la solicitud con IVA. Rojo: margen < minimo (p. ej. bajo costo).
    Amarillo: margen < recomendado o descuento arriba del maximo por margen. Verde: lo demas."""
    cfg = await config_semaforo(db)
    costos = {sku: (float(c) if c is not None else None) for sku, c in
              (await db.execute(select(Producto.sku, Producto.costo).where(Producto.sku.in_([p.sku for p in partidas])))).all()}
    filas, ing, uti, sin_costo = [], 0.0, 0.0, 0
    for p in partidas:
        costo = costos.get(p.sku)
        if costo is None:
            sin_costo += 1
            filas.append({"sku": p.sku, "color": "sin_costo", "margen_pct": None})
            continue
        pd_ = float(p.precio) / IVA * (1 - porcentaje / 100)
        m = (pd_ - costo) / pd_ * 100 if pd_ > 0 else -100.0
        col = "rojo" if m < cfg["margen_minimo"] else "amarillo" if m < cfg["margen_recomendado"] else "verde"
        ing += pd_ * float(p.cantidad)
        uti += (pd_ - costo) * float(p.cantidad)
        filas.append({"sku": p.sku, "color": col, "margen_pct": round(m, 1)})
    color = max((f["color"] for f in filas if f["color"] in ORDEN), key=ORDEN.get, default=None)
    exceso = limite is not None and float(total) * porcentaje / 100 > float(limite)
    if exceso and (color is None or ORDEN[color] < 1):
        color = "amarillo"
    razones = []
    if any(f["color"] == "rojo" for f in filas):
        razones.append(f"Hay productos con margen menor al mínimo ({cfg['margen_minimo']:g} %).")
    if any(f["color"] == "amarillo" for f in filas):
        razones.append(f"Hay productos con margen menor al recomendado ({cfg['margen_recomendado']:g} %).")
    if exceso:
        razones.append("El descuento supera el máximo permitido por margen.")
    return {"color": color or "sin_datos", "margen_pct": round(uti / ing * 100, 1) if ing else None, "exceso": exceso,
            "sin_costo": sin_costo, "partidas": filas, "razones": razones, "config": cfg}


def sanear_semaforo(sem: dict, u) -> dict:
    """Quien no ve margenes recibe solo el color y mensajes sin cifras."""
    if ve_margen(u):
        return sem
    razones = []
    if sem["color"] == "rojo":
        razones.append("Con este descuento la venta no es viable.")
    elif sem["color"] == "amarillo":
        razones.append("Con este descuento la venta es viable solo con autorización expresa; no se recomienda.")
    return {"color": sem["color"], "sin_costo": sem["sin_costo"], "razones": razones,
            "partidas": [{"sku": f["sku"], "color": f["color"]} for f in sem["partidas"]]}
