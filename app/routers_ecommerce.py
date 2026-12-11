"""Ventas e-commerce (Mercado Libre, Amazon, FULL, etc.): area aparte de las tiendas, con sus propios permisos."""
from calendar import monthrange
from collections import defaultdict
from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario, Almacen, VentaLinea
from .seguridad import usuario_actual
from .routers_reportes import mx, pc, canal_de, MESES

router = APIRouter(prefix="/api/ecommerce", tags=["ecommerce"])
VER_ECOM = ("admin", "ecommerce", "director_general")


@router.get("")
async def ecommerce(mes: str = "", u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    if u.rol not in VER_ECOM:
        raise HTTPException(403, "No tienes acceso a las ventas e-commerce")
    maestro = {a.codigo: a for a in (await db.execute(select(Almacen))).scalars()}
    cods = [c for c, a in maestro.items() if canal_de(a) == "ecommerce"]
    ult = (await db.execute(select(func.max(VentaLinea.fecha)).where(VentaLinea.almacen.in_(cods)))).scalar_one() if cods else None
    if not ult:
        return {"vacio": True, "relato": ["Aún no hay ventas de e-commerce cargadas. Los almacenes de tipo e-commerce del maestro (Mercado Libre, FULL, Amazon…) se separan solos de las tiendas."]}
    mm = func.date_trunc("month", VentaLinea.fecha).label("m")
    por_mes = {(m.year, m.month): float(t) for m, t in (await db.execute(select(mm, func.sum(VentaLinea.precio_total)).where(VentaLinea.almacen.in_(cods)).group_by(mm))).all()}
    try:
        y, m = (int(x) for x in (mes or ult.isoformat()[:7]).split("-"))
        d0 = date(y, m, 1)
    except ValueError:
        raise HTTPException(400, "Mes invalido (usa AAAA-MM)")
    d1 = date(y, m, monthrange(y, m)[1])
    ls = (await db.execute(select(VentaLinea).where(VentaLinea.almacen.in_(cods), VentaLinea.fecha >= d0, VentaLinea.fecha <= d1))).scalars().all()
    plat, cat, grp, prod, dia, cli = {}, defaultdict(float), defaultdict(float), {}, defaultdict(float), defaultdict(float)
    for l in ls:
        t = float(l.precio_total)
        a = maestro[l.almacen]
        p = plat.setdefault(l.almacen, {"plataforma": a.nombre or l.almacen, "neto": 0.0, "docs": defaultdict(float), "piezas": 0.0})
        p["neto"] += t; p["docs"][(l.serie, l.doc_entry)] += t; p["piezas"] += float(l.cantidad)
        cat[l.tipo_producto or "Sin tipo"] += t; grp[l.grupo or "Sin grupo"] += t; dia[l.fecha.isoformat()] += t
        cli[l.cliente or "Sin cliente"] += t
        q = prod.setdefault(l.cod_articulo, {"sku": l.cod_articulo, "descripcion": l.descripcion, "neto": 0.0, "cantidad": 0.0})
        q["neto"] += t; q["cantidad"] += float(l.cantidad)
    plataformas = sorted(({"plataforma": p["plataforma"], "neto": round(p["neto"], 2), "pedidos": sum(1 for x in p["docs"].values() if x > 0), "piezas": round(p["piezas"], 2)} for p in plat.values()), key=lambda x: -x["neto"])
    neto = sum(p["neto"] for p in plataformas)
    pedidos = sum(p["pedidos"] for p in plataformas)
    ordenar = lambda dct, n=10: sorted(({"nombre": k, "neto": round(v, 2)} for k, v in dct.items()), key=lambda x: -x["neto"])[:n]
    top_prod = sorted(({**p, "neto": round(p["neto"], 2), "cantidad": round(p["cantidad"], 2)} for p in prod.values()), key=lambda x: -x["neto"])[:10]
    R = []
    corte = ult if (ult.year, ult.month) == (y, m) else d1
    if neto > 0:
        R.append(f"Con corte al {corte.day} de {MESES[m-1]}, e-commerce lleva {mx(neto)} de venta neta en {pedidos} pedidos, con ticket promedio de {mx(neto/pedidos) if pedidos else 0}.")
        if plataformas:
            R.append(f"{plataformas[0]['plataforma']} concentra {pc(plataformas[0]['neto']/neto*100)} de la venta del periodo.")
        c = ordenar(cat, 1)
        if c:
            R.append(f"Por tipo de producto, {c[0]['nombre']} es lo que más vende ({pc(c[0]['neto']/neto*100)}).")
        if top_prod:
            R.append(f"Producto más vendido por importe: {top_prod[0]['descripcion']} ({mx(top_prod[0]['neto'])}).")
        mp = ordenar(cli, 1)
        if mp and neto and mp[0]["neto"] / neto > 0.3:
            R.append(f"Ojo: {mp[0]['nombre']} representa {pc(mp[0]['neto']/neto*100)} de la venta; revisa dependencia de un solo cliente.")
    else:
        R.append("No hay venta neta de e-commerce en este periodo.")
    meses_ls = sorted({f"{a}-{b:02d}" for a, b in por_mes}, reverse=True)
    return {"vacio": False, "mes": f"{y}-{m:02d}", "meses": meses_ls, "corte": corte.isoformat(), "relato": R,
            "kpis": {"neto": round(neto, 2), "pedidos": pedidos, "ticket_prom": round(neto / pedidos, 2) if pedidos else None},
            "plataformas": plataformas, "categorias": ordenar(cat), "grupos": ordenar(grp, 8), "productos": top_prod,
            "dias": [{"fecha": k, "neto": round(v, 2)} for k, v in sorted(dia.items())],
            "mensual": [{"mes": f"{a}-{b:02d}", "neto": round(v, 2)} for (a, b), v in sorted(por_mes.items())],
            "avisos": ["Pedidos = documentos con importe positivo; las cancelaciones se descuentan de la venta."]}
