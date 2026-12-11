import re
from datetime import date
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Solicitud, Partida, Bitacora, Usuario, Sucursal, Producto
from .seguridad import usuario_actual, exigir
from .servicios import siguiente_folio, limite_monto, registrar, vencer, ahora, fin_del_dia, evaluar_preautorizado, evaluar_semaforo, ve_margen, sanear_semaforo

router = APIRouter(prefix="/api", tags=["solicitudes"])
D = Decimal


class PartidaIn(BaseModel):
    sku: str
    descripcion: str = ""
    cantidad: float
    precio: float


class SolicitudIn(BaseModel):
    cliente: str
    telefono: str
    correo: str | None = None
    rfc: str | None = None
    cp: str | None = None
    comentario: str | None = None
    partidas: list[PartidaIn]
    sucursal_id: int | None = None
    previa_id: int | None = None


class ValidarIn(BaseModel):
    accion: str  # autorizar | rechazar
    porcentaje: float | None = None  # % de descuento sobre el total
    motivo: str | None = None
    confirmar_exceso: bool = False


class AplicarIn(BaseModel):
    fecha_aplicacion: date
    folio_r1: str


class DatosIn(BaseModel):
    cliente: str
    telefono: str
    correo: str | None = None
    rfc: str | None = None
    cp: str | None = None


def total_de(ps) -> Decimal:
    return sum((D(str(p.cantidad)) * D(str(p.precio)) for p in ps), D(0)).quantize(D("0.01"))


def pct(monto, total):
    return round(float(monto) / float(total) * 100, 2) if total else 0


def ser(s: Solicitud, suc: dict, usr: dict, detalle=False, margen=False):
    d = {"id": s.id, "folio": s.folio, "creada_en": s.creada_en, "sucursal_id": s.sucursal_id,
         "sucursal": suc.get(s.sucursal_id), "creada_por": usr.get(s.creada_por), "cliente": s.cliente,
         "estado": s.estado, "total": float(s.total),
         "monto_autorizado": float(s.monto_autorizado) if s.monto_autorizado is not None else None,
         "pct_autorizado": pct(s.monto_autorizado, s.total) if s.monto_autorizado is not None else None,
         "vence_en": s.vence_en, "previa_id": s.previa_id, "preautorizada": s.preautorizada}
    if detalle:
        d.update({"telefono": s.telefono, "correo": s.correo, "rfc": s.rfc, "cp": s.cp, "preautorizada": s.preautorizada,
                  "comentario": s.comentario, "motivo_rechazo": s.motivo_rechazo,
                  "exceso_confirmado": s.exceso_confirmado, "validada_por": usr.get(s.validada_por),
                  "validada_en": s.validada_en, "aplicada_por": usr.get(s.aplicada_por), "aplicada_en": s.aplicada_en,
                  "fecha_aplicacion": s.fecha_aplicacion, "folio_r1": s.folio_r1,
                  "partidas": [{"sku": p.sku, "descripcion": p.descripcion, "cantidad": float(p.cantidad),
                                "precio": float(p.precio), "tipo": p.tipo, "importe": float(p.cantidad * p.precio)} for p in s.partidas]})
    if detalle and margen:
        d["limite_monto"] = float(s.limite_monto) if s.limite_monto is not None else None
    return d


async def mapas(db):
    suc = {s.id: s.nombre for s in (await db.execute(select(Sucursal))).scalars()}
    usr = {u.id: u.nombre for u in (await db.execute(select(Usuario))).scalars()}
    return suc, usr


async def zona_sucursales(db, u):
    return [r[0] for r in (await db.execute(select(Sucursal.id).where(Sucursal.zona_id == u.zona_id))).all()]


async def puede_ver(db, u: Usuario, s: Solicitud) -> bool:
    if u.rol in ("admin", "consulta"):
        return True
    if u.rol in ("sucursal", "gerente"):
        return s.sucursal_id == u.sucursal_id
    if u.rol == "encargado":
        return s.sucursal_id in await zona_sucursales(db, u)
    return False


async def cargar(db, sid, u) -> Solicitud:
    s = await db.get(Solicitud, sid)
    if not s or not await puede_ver(db, u, s):
        raise HTTPException(404, "Solicitud no encontrada")
    return s


def limpiar_bitacora(t: str | None) -> str | None:
    """Quita cifras de margen de la bitacora (tambien de entradas anteriores a este cambio)."""
    if not t:
        return t
    return re.sub(r",? margen -?\d+(\.\d+)? ?%", "", t)


def limpiar_cp(c: str | None) -> str | None:
    c = (c or "").strip()
    if not c:
        return None
    if not re.fullmatch(r"\d{5}", c):
        raise HTTPException(400, "El código postal debe tener 5 dígitos")
    return c


def limpiar_tel(t: str) -> str:
    dig = re.sub(r"\D", "", t or "")
    if len(dig) < 10:
        raise HTTPException(400, "El teléfono debe tener al menos 10 digitos")
    return t.strip()


@router.post("/solicitudes")
async def crear(d: SolicitudIn, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    exigir(u, "sucursal", "gerente")
    sid = u.sucursal_id if u.rol != "admin" else d.sucursal_id
    if not sid:
        raise HTTPException(400, "Falta la sucursal")
    if not d.cliente.strip():
        raise HTTPException(400, "Escribe el nombre o razón social del cliente")
    tel = limpiar_tel(d.telefono)
    cp = limpiar_cp(d.cp)
    if not d.partidas:
        raise HTTPException(400, "Agrega al menos un producto")
    partidas = []
    for p in d.partidas:
        if p.cantidad <= 0 or p.precio <= 0:
            raise HTTPException(400, f"{p.sku}: cantidad y precio deben ser mayores a cero")
        pr = await db.get(Producto, p.sku.strip())
        partidas.append(Partida(sku=p.sku.strip(), descripcion=(pr.descripcion if pr else p.descripcion).strip(),
                                cantidad=p.cantidad, precio=p.precio, grupo=pr.grupo if pr else None,
                                familia=pr.familia if pr else None, tipo=pr.tipo if pr else None))
        if not pr and not p.descripcion.strip():
            raise HTTPException(400, f"{p.sku}: SKU fuera de catálogo, escribe la descripción")
    total = total_de(partidas)
    if d.previa_id:
        pv = await db.get(Solicitud, d.previa_id)
        if not pv or pv.sucursal_id != sid or pv.estado != "rechazada":
            raise HTTPException(400, "Solo se puede ligar a una solicitud rechazada de la misma sucursal")
    s = Solicitud(folio=await siguiente_folio(db), sucursal_id=sid, creada_por=u.id, cliente=d.cliente.strip(),
                  telefono=tel, correo=d.correo, rfc=(d.rfc or None) and d.rfc.strip().upper(), cp=cp,
                  comentario=d.comentario, total=total, descuento_sugerido=0,
                  previa_id=d.previa_id, partidas=partidas)
    db.add(s)
    await db.flush()
    await registrar(db, s.id, u.nombre, "creada", f"Solicitud de descuento guardada por ${total:,.2f}"
                    + (f"; corrige la solicitud {pv.folio}" if d.previa_id else ""))
    await db.commit()
    return {"id": s.id, "folio": s.folio, "estado": s.estado}


@router.get("/solicitudes")
async def lista(vista: str = "mias", estado: str | None = None, q: str = "", sucursal_id: int | None = None,
                limite: int = Query(200, le=500), u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    await vencer(db)
    qs = select(Solicitud).order_by(Solicitud.id.desc()).limit(limite)
    if u.rol in ("sucursal", "gerente"):
        qs = qs.where(Solicitud.sucursal_id == u.sucursal_id)
    if vista == "mias" and u.rol in ("sucursal", "gerente", "admin"):
        qs = qs.where(Solicitud.creada_por == u.id)
    elif u.rol == "encargado":
        qs = qs.where(Solicitud.sucursal_id.in_(await zona_sucursales(db, u)))
    if vista == "validar":
        exigir(u, "gerente")
        qs = qs.where(Solicitud.estado == "guardada")
        if u.rol != "admin":  # el admin puede validar las suyas para probar el flujo completo
            qs = qs.where(Solicitud.creada_por != u.id)
    elif vista == "aplicar":
        exigir(u, "encargado")
        qs = qs.where(Solicitud.estado == "autorizada")
    if estado:
        qs = qs.where(Solicitud.estado == estado)
    if sucursal_id and u.rol in ("admin", "consulta"):
        qs = qs.where(Solicitud.sucursal_id == sucursal_id)
    if q.strip():
        qs = qs.where(or_(Solicitud.folio.ilike(f"%{q.strip()}%"), Solicitud.cliente.ilike(f"%{q.strip()}%")))
    suc, usr = await mapas(db)
    return [ser(s, suc, usr) for s in (await db.execute(qs)).scalars()]


@router.get("/resumen")
async def resumen(u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    await vencer(db)
    out = {"por_validar": 0, "por_aplicar": 0, "rechazadas": 0}
    if u.rol == "admin":
        out["por_validar"] = (await db.execute(select(func.count()).select_from(Solicitud).where(Solicitud.estado == "guardada"))).scalar_one()
        out["por_aplicar"] = (await db.execute(select(func.count()).select_from(Solicitud).where(Solicitud.estado == "autorizada"))).scalar_one()
    if u.rol == "gerente":
        out["por_validar"] = (await db.execute(select(func.count()).select_from(Solicitud).where(
            Solicitud.sucursal_id == u.sucursal_id, Solicitud.estado == "guardada", Solicitud.creada_por != u.id))).scalar_one()
    if u.rol == "encargado":
        out["por_aplicar"] = (await db.execute(select(func.count()).select_from(Solicitud).where(
            Solicitud.sucursal_id.in_(await zona_sucursales(db, u)), Solicitud.estado == "autorizada"))).scalar_one()
    if u.rol in ("sucursal", "gerente", "admin"):
        out["rechazadas"] = (await db.execute(select(func.count()).select_from(Solicitud).where(
            Solicitud.creada_por == u.id, Solicitud.estado == "rechazada"))).scalar_one()
    return out


@router.get("/solicitudes/{sid}")
async def detalle(sid: int, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    await vencer(db)
    s = await cargar(db, sid, u)
    suc, usr = await mapas(db)
    d = ser(s, suc, usr, True, ve_margen(u))
    d["bitacora"] = [{"en": b.en, "usuario": b.usuario, "accion": b.accion, "detalle": b.detalle if ve_margen(u) else limpiar_bitacora(b.detalle)}
                     for b in (await db.execute(select(Bitacora).where(Bitacora.solicitud_id == sid).order_by(Bitacora.id))).scalars()]
    pv = await db.get(Solicitud, s.previa_id) if s.previa_id else None
    d["previa_folio"] = pv.folio if pv else None
    nueva = (await db.execute(select(Solicitud.folio).where(Solicitud.previa_id == sid))).scalars().first()
    d["corregida_en"] = nueva
    if s.estado == "guardada":
        pre = await evaluar_preautorizado(db, s.partidas, 0)
        lim = await limite_monto(db, s.partidas)
        d["ref_preautorizado_pct"] = pct(pre["maximo"], s.total) if pre["maximo"] else None
        if ve_margen(u):
            d["ref_limite_pct"] = pct(lim, s.total) if lim is not None else None
    if u.rol != "sucursal":  # semaforo para todos menos la sucursal; el margen solo para roles con permiso
        d["semaforo"] = s.semaforo
        if ve_margen(u):
            d["margen_pct"] = float(s.margen_pct) if s.margen_pct is not None else None
    d["puede_validar"] = s.estado == "guardada" and (u.rol == "admin" or (u.rol == "gerente" and s.creada_por != u.id))
    d["puede_aplicar"] = u.rol in ("encargado", "admin") and s.estado == "autorizada"
    d["puede_corregir_datos"] = d["puede_validar"]
    return d


@router.put("/solicitudes/{sid}/datos")
async def corregir_datos(sid: int, d: DatosIn, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    exigir(u, "gerente")
    s = await cargar(db, sid, u)
    if s.estado != "guardada" or (s.creada_por == u.id and u.rol != "admin"):
        raise HTTPException(400, "Solo puedes corregir datos de solicitudes guardadas que no capturaste")
    nuevo = {"cliente": d.cliente.strip(), "telefono": limpiar_tel(d.telefono), "correo": d.correo or None,
             "rfc": (d.rfc or "").strip().upper() or None, "cp": limpiar_cp(d.cp)}
    cambios = []
    for k, v in nuevo.items():
        if getattr(s, k) != v:
            cambios.append(f"{k}: '{getattr(s, k) or ''}' -> '{v or ''}'")
            setattr(s, k, v)
    if cambios:
        await registrar(db, s.id, u.nombre, "datos_corregidos", "; ".join(cambios))
        await db.commit()
    return {"ok": True, "cambios": len(cambios)}


@router.get("/solicitudes/{sid}/semaforo")
async def semaforo(sid: int, pct: float = 0, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    exigir(u, "gerente", "encargado", "consulta")
    s = await cargar(db, sid, u)
    if not (0 <= pct <= 100):
        raise HTTPException(400, "Porcentaje fuera de rango")
    return sanear_semaforo(await evaluar_semaforo(db, s.partidas, pct, s.total, await limite_monto(db, s.partidas)), u)


@router.post("/solicitudes/{sid}/validar")
async def validar(sid: int, d: ValidarIn, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    exigir(u, "gerente")
    s = await cargar(db, sid, u)
    if s.creada_por == u.id and u.rol != "admin":
        raise HTTPException(403, "No puedes validar una solicitud que capturaste tú")
    if s.estado != "guardada":
        raise HTTPException(400, f"La solicitud ya está {s.estado}")
    if d.accion == "rechazar":
        if not (d.motivo or "").strip():
            raise HTTPException(400, "El motivo del rechazo es obligatorio")
        s.estado, s.motivo_rechazo = "rechazada", d.motivo.strip()
        s.validada_por, s.validada_en = u.id, ahora()
        await registrar(db, s.id, u.nombre, "rechazada", s.motivo_rechazo)
    elif d.accion == "autorizar":
        if d.porcentaje is None or not (0 < d.porcentaje <= 100):
            raise HTTPException(400, "Captura el porcentaje de descuento (mayor a 0 y hasta 100)")
        monto = (s.total * D(str(d.porcentaje)) / 100).quantize(D("0.01"))
        lim = await limite_monto(db, s.partidas)
        sem = await evaluar_semaforo(db, s.partidas, d.porcentaje, s.total, lim)
        if sem["color"] == "rojo":
            raise HTTPException(400, "Semáforo en rojo: con este porcentaje la venta no es viable. No se puede autorizar; baja el porcentaje o rechaza la solicitud.")
        if sem["color"] == "amarillo" and not d.confirmar_exceso:
            raise HTTPException(409, {"codigo": "exceso_margen",
                                      "mensaje": "Semáforo en amarillo, descuento no recomendado: " + " ".join(sanear_semaforo(sem, u)["razones"])})
        pre = await evaluar_preautorizado(db, s.partidas, monto)
        s.estado, s.monto_autorizado, s.limite_monto, s.exceso_confirmado = "autorizada", monto, lim, sem["color"] == "amarillo"
        s.semaforo, s.margen_pct = sem["color"], sem["margen_pct"]
        s.preautorizada = bool(pre["aplica"])
        s.validada_por, s.validada_en = u.id, ahora()
        s.vence_en = fin_del_dia(s.validada_en)
        await registrar(db, s.id, u.nombre, "autorizada",
                        f"Descuento {d.porcentaje:g} % = ${monto:,.2f}" + ("; dentro de lo preautorizado" if pre["aplica"] else "")
                        + f"; semáforo {sem['color']}"
                        + ("; no recomendado, confirmado por el gerente" if sem["color"] == "amarillo" else ""))
    else:
        raise HTTPException(400, "Acción no válida")
    await db.commit()
    return {"ok": True, "estado": s.estado}


@router.post("/solicitudes/{sid}/aplicar")
async def aplicar(sid: int, d: AplicarIn, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    exigir(u, "encargado")
    await vencer(db)
    s = await cargar(db, sid, u)
    if s.estado == "vencida":
        raise HTTPException(400, "La autorización venció; la sucursal debe solicitar de nuevo")
    if s.estado != "autorizada":
        raise HTTPException(400, f"La solicitud está {s.estado}")
    if not d.folio_r1.strip():
        raise HTTPException(400, "Captura el folio de la operación en R1")
    if d.fecha_aplicacion > ahora().date():
        raise HTTPException(400, "La fecha de aplicacion no puede ser futura")
    s.estado, s.aplicada_por, s.aplicada_en = "aplicada", u.id, ahora()
    s.fecha_aplicacion, s.folio_r1 = d.fecha_aplicacion, d.folio_r1.strip()
    await registrar(db, s.id, u.nombre, "aplicada", f"Folio R1 {s.folio_r1}, fecha {d.fecha_aplicacion.strftime('%d/%m/%Y')}")
    await db.commit()
    return {"ok": True}


@router.get("/tablero")
async def tablero(dias: int = 30, u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    exigir(u, "consulta", "gerente", "encargado")
    await vencer(db)
    desde = ahora().replace(hour=0, minute=0, second=0, microsecond=0)
    from datetime import timedelta
    desde = desde - timedelta(days=max(1, min(dias, 365)))
    qs = select(Solicitud).where(Solicitud.creada_en >= desde)
    if u.rol == "gerente":
        qs = qs.where(Solicitud.sucursal_id == u.sucursal_id)
    elif u.rol == "encargado":
        qs = qs.where(Solicitud.sucursal_id.in_(await zona_sucursales(db, u)))
    rows = (await db.execute(qs)).scalars().all()
    suc, _ = await mapas(db)
    est = {e: 0 for e in ("guardada", "autorizada", "aplicada", "rechazada", "vencida")}
    por = {}
    horas = []
    for s in rows:
        est[s.estado] += 1
        x = por.setdefault(suc.get(s.sucursal_id), {"sucursal": suc.get(s.sucursal_id), "solicitudes": 0, "autorizado": 0.0, "rechazadas": 0})
        x["solicitudes"] += 1
        if s.estado in ("autorizada", "aplicada", "vencida") and s.monto_autorizado:
            x["autorizado"] += float(s.monto_autorizado)
        x["rechazadas"] += s.estado == "rechazada"
        if s.validada_en:
            horas.append((s.validada_en - s.creada_en).total_seconds() / 3600)
    aplicado = sum(float(s.monto_autorizado or 0) for s in rows if s.estado == "aplicada")
    return {"dias": dias, "total": len(rows), "estados": est, "monto_aplicado": aplicado,
            "horas_validacion_prom": round(sum(horas) / len(horas), 1) if horas else None,
            "por_sucursal": sorted(por.values(), key=lambda x: -x["solicitudes"])}
