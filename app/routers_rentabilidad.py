"""Matriz de rentabilidad de productos (como el demo 'Actual product matrix'): utilidad bruta vs margen por SKU, solo tiendas fisicas."""
from calendar import monthrange
from collections import defaultdict
from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario, Almacen, VentaLinea, SkuInfo, Producto
from .seguridad import usuario_actual
from .routers_ventas import norm

router = APIRouter(prefix="/api/rentabilidad", tags=["rentabilidad"])
VER_RENT = ("admin", "consulta", "director_general", "director_comercial")

# Mismos cuadrantes y nombres del demo: utilidad bruta (top 25 %, los valores iguales al corte cuentan como altos) contra margen (>= margen total).
GRUPOS = {
    "estrella": ("Estrellas de utilidad", "Alta utilidad · Alto margen", "Proteger disponibilidad y priorizar la venta."),
    "ancla": ("Anclas de utilidad", "Alta utilidad · Bajo margen", "Proteger precio y revisar costo antes de descontar."),
    "oportunidad": ("Oportunidades de margen", "Baja utilidad · Alto margen", "Probar visibilidad, paquetes y apoyo de ventas."),
    "revisar": ("Para revisar", "Baja utilidad · Bajo margen", "Revisar demanda, stock y rol en el surtido."),
}


def tiendas_filtro():
    return and_(func.lower(Almacen.tipo).like("sucursal%"))


async def datos_sku(db, d0: date, d1: date):
    """Venta neta, piezas netas, tickets, costo y categoria por SKU (solo tiendas)."""
    q = (select(VentaLinea.cod_articulo, func.max(VentaLinea.descripcion), func.max(VentaLinea.grupo), func.sum(VentaLinea.precio_total), func.sum(VentaLinea.cantidad))
         .join(Almacen, Almacen.codigo == VentaLinea.almacen).where(tiendas_filtro(), VentaLinea.fecha >= d0, VentaLinea.fecha <= d1, VentaLinea.cod_articulo.is_not(None))
         .group_by(VentaLinea.cod_articulo))
    base = {s: {"sku": s, "descripcion": de, "grupo": g, "neto": float(n or 0), "piezas": float(c or 0), "tickets": 0} for s, de, g, n, c in (await db.execute(q)).all()}
    doc = (select(VentaLinea.cod_articulo.label("s"), VentaLinea.serie.label("se"), VentaLinea.doc_entry.label("de"), func.sum(VentaLinea.precio_total).label("t"))
           .join(Almacen, Almacen.codigo == VentaLinea.almacen).where(tiendas_filtro(), VentaLinea.fecha >= d0, VentaLinea.fecha <= d1, VentaLinea.cod_articulo.is_not(None))
           .group_by(VentaLinea.cod_articulo, VentaLinea.serie, VentaLinea.doc_entry).subquery())
    for s, n in (await db.execute(select(doc.c.s, func.count()).where(doc.c.t > 0).group_by(doc.c.s))).all():
        if s in base:
            base[s]["tickets"] = n
    info = {s: (c, cat) for s, c, cat in (await db.execute(select(SkuInfo.sku, SkuInfo.costo, SkuInfo.categoria))).all()}
    cat_costo = {s: c for s, c in (await db.execute(select(Producto.sku, Producto.costo).where(Producto.costo.is_not(None)))).all()}
    for s, r in base.items():
        c, cat = info.get(s, (None, None))
        costo = float(c) if c is not None else (float(cat_costo[s]) if s in cat_costo else None)
        r["costo"], r["categoria"] = costo, cat or r["grupo"] or "Sin categoría"
    return base


@router.get("")
async def rentabilidad(desde: str = "", hasta: str = "", categoria: str = "", grupo: str = "", q: str = "",
                       u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    if u.rol not in VER_RENT:
        raise HTTPException(403, "No tienes acceso a la rentabilidad de productos")
    ult = (await db.execute(select(func.max(VentaLinea.fecha)))).scalar_one()
    if not ult:
        return {"vacio": True, "aviso": "Aún no hay ventas cargadas."}
    try:
        d0 = date.fromisoformat(desde + "-01") if desde else date(ult.year, 1, 1)
        h = date.fromisoformat(hasta + "-01") if hasta else ult
    except ValueError:
        raise HTTPException(400, "Periodo invalido (usa AAAA-MM)")
    d1 = date(h.year, h.month, monthrange(h.year, h.month)[1]) if hasta else ult
    base = await datos_sku(db, d0, d1)
    costeados = [r for r in base.values() if r["costo"] is not None and r["piezas"] > 0 and r["neto"] > 0]
    sin_costo = [r for r in base.values() if r["costo"] is None and r["neto"] > 0]
    for r in costeados:
        r["cogs"] = r["costo"] * r["piezas"]
        r["utilidad"] = r["neto"] - r["cogs"]
        r["margen"] = r["utilidad"] / r["neto"] * 100
    tot_neto, tot_util = sum(r["neto"] for r in costeados), sum(r["utilidad"] for r in costeados)
    margen_tot = tot_util / tot_neto * 100 if tot_neto else None
    utils = sorted(r["utilidad"] for r in costeados)
    corte_vol = utils[int((len(utils) - 1) * 0.75)] if utils else 0  # alta utilidad = cuartil superior
    for r in costeados:
        alto_v, alto_m = r["utilidad"] >= corte_vol, r["margen"] >= margen_tot
        r["grupo_rent"] = "estrella" if alto_v and alto_m else "ancla" if alto_v else "oportunidad" if alto_m else "revisar"
    cats = defaultdict(int)
    for r in costeados:
        cats[r["categoria"]] += 1
    filtradas = [r for r in costeados if (not categoria or r["categoria"] == categoria) and (not grupo or r["grupo_rent"] == grupo)
                 and all(t in norm(r["sku"] + " " + (r["descripcion"] or "")) for t in norm(q).split())]
    resumen = []
    for k, (nom, sub, accion) in GRUPOS.items():
        g = [r for r in costeados if r["grupo_rent"] == k and (not categoria or r["categoria"] == categoria)]
        n_, c_, u_, t_ = sum(r["neto"] for r in g), sum(r["cogs"] for r in g), sum(r["utilidad"] for r in g), sum(r["tickets"] for r in g)
        resumen.append({"clave": k, "nombre": nom, "criterio": sub, "accion": accion, "skus": len(g), "piezas": round(sum(r["piezas"] for r in g), 1), "neto": round(n_, 2), "participacion": round(n_ / tot_neto * 100, 1) if tot_neto else None,
                        "cogs": round(c_, 2), "tickets": t_, "venta_por_ticket": round(n_ / t_, 2) if t_ else None, "utilidad": round(u_, 2),
                        "participacion_utilidad": round(u_ / tot_util * 100, 1) if tot_util else None, "margen": round(u_ / n_ * 100, 1) if n_ else None})
    por = {g["clave"]: g for g in resumen}
    L = []
    if costeados:
        e = por["estrella"]
        L.append(f"{e['skus']} {'estrella deja' if e['skus'] == 1 else 'estrellas dejan'} el {e['participacion_utilidad'] or 0:.0f} % de la utilidad bruta (utilidad de ${corte_vol:,.0f} o más por SKU y margen de {margen_tot:.0f} % o más).")
        v = por["ancla"]
        if v["skus"]:
            L.append(f"{v['skus']} {'ancla deja' if v['skus'] == 1 else 'anclas dejan'} utilidad alta con margen de {v['margen']:.0f} % ({v['participacion']:.0f} % de la venta): cuidar precio y revisar costo antes de descontar.")
        j = por["oportunidad"]
        if j["skus"]:
            L.append(f"{j['skus']} {'oportunidad' if j['skus'] == 1 else 'oportunidades'} de margen: buen margen pero poca utilidad ({j['participacion']:.0f} % de la venta); probar visibilidad, paquetes y apoyo de ventas.")
        rv = por["revisar"]
        if rv["skus"]:
            L.append(f"{rv['skus']} SKU con poca utilidad y poco margen suman {rv['participacion']:.0f} % de la venta: revisar si conviene manejarlos bajo pedido.")
    if sin_costo:
        L.append(f"{len(sin_costo)} SKU con venta no tienen costo y no se pudieron clasificar.")
    top = sorted(filtradas, key=lambda r: -r["utilidad"])[:300]
    return {"vacio": False, "desde": d0.isoformat()[:7], "hasta": d1.isoformat()[:7], "corte": ult.isoformat(), "categoria_origen": "clasificación cargada" if (await db.execute(select(func.count()).select_from(SkuInfo).where(SkuInfo.categoria.is_not(None)))).scalar_one() else "grupo de SAP",
            "lecturas": L, "resumen": resumen, "total": {"skus": len(costeados), "neto": round(tot_neto, 2), "cogs": round(tot_neto - tot_util, 2), "utilidad": round(tot_util, 2), "margen": round(margen_tot, 1) if margen_tot is not None else None},
            "umbrales": {"utilidad": round(corte_vol, 2), "margen": round(margen_tot, 1) if margen_tot is not None else None},
            "categorias": sorted(({"nombre": k, "skus": v} for k, v in cats.items()), key=lambda x: -x["skus"]),
            "sin_costo": {"skus": len(sin_costo), "neto": round(sum(r["neto"] for r in sin_costo), 2), "ejemplos": [{"sku": r["sku"], "descripcion": r["descripcion"], "neto": round(r["neto"], 2)} for r in sorted(sin_costo, key=lambda r: -r["neto"])[:8]]},
            "filas": [{"sku": r["sku"], "descripcion": r["descripcion"], "categoria": r["categoria"], "neto": round(r["neto"], 2), "cogs": round(r["cogs"], 2), "piezas": round(r["piezas"], 1), "tickets": r["tickets"],
                       "venta_por_ticket": round(r["neto"] / r["tickets"], 2) if r["tickets"] else None, "utilidad": round(r["utilidad"], 2), "margen": round(r["margen"], 1), "grupo": r["grupo_rent"]} for r in top],
            "n_filas": len(filtradas)}
