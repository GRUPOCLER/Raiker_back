"""Panel de pendientes de carga (alertas para el administrador) y carga de costos/categorias por SKU."""
import csv, io
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario, Almacen, VentaLinea, SkuInfo, Producto, Presupuesto, MetaVendedor, VentaHistorica
from .seguridad import usuario_actual, exigir
from .routers_ventas import norm, num, txt
from .routers_reportes import MESES, canal_de

router = APIRouter(prefix="/api/pendientes", tags=["pendientes"])


def admin(u: Usuario = Depends(usuario_actual)):
    exigir(u, "admin")
    return u


def lista(xs, n=8):
    xs = list(xs)
    return ", ".join(xs[:n]) + ("…" if len(xs) > n else "")


@router.get("")
async def pendientes(u=Depends(admin), db: AsyncSession = Depends(get_db)):
    hoy = datetime.now(ZoneInfo("America/Mexico_City")).date()
    P = []

    def add(nivel, clave, titulo, detalle, donde, n=None):
        P.append({"nivel": nivel, "clave": clave, "titulo": titulo, "detalle": detalle, "donde": donde, "cantidad": n})

    maestro = (await db.execute(select(Almacen))).scalars().all()
    tiendas = [a for a in maestro if canal_de(a) == "sucursal" and norm(a.estatus) != "inactiva" and "cerrada" not in norm(a.tipo)]
    if not maestro:
        add("urgente", "maestro", "Falta el maestro de almacenes", "Sube el libro DATOS SUCURSALES: sin él no hay nombres correctos, supervisores ni separación tienda/e-commerce.", "almacenes")
    ult = (await db.execute(select(func.max(VentaLinea.fecha)))).scalar_one()
    n_lineas = (await db.execute(select(func.count()).select_from(VentaLinea))).scalar_one()
    if not n_lineas:
        add("urgente", "ventas", "No hay ventas cargadas", "Sube el reporte de ventas de SAP (export Consulta1).", "cargar")
    else:
        mm = func.date_trunc("month", VentaLinea.fecha).label("m")
        meses_sap = {(m.year, m.month) for (m,) in (await db.execute(select(mm).group_by(mm))).all()}
        faltan = [MESES[m - 1] for m in range(1, hoy.month) if (hoy.year, m) not in meses_sap]
        if faltan:
            add("urgente", "ventas_meses", f"Faltan ventas de {hoy.year}", f"Meses sin carga: {lista(faltan, 12)}. Sin ellos el resumen anual, el promedio y la matriz de rentabilidad quedan incompletos.", "cargar", len(faltan))
        atraso = (hoy - ult).days
        if atraso > 2:
            add("atencion", "ventas_atraso", "Ventas desactualizadas", f"El último día cargado es {ult.strftime('%d/%m/%Y')} ({atraso} días atrás).", "cargar")
        con_venta = {c for (c,) in (await db.execute(select(func.distinct(VentaLinea.almacen)).where(VentaLinea.fecha >= date(ult.year, ult.month, 1)))).all()}
        sin_venta = [a.nombre for a in tiendas if a.nombre and a.codigo not in con_venta]
        if sin_venta:
            add("atencion", "tiendas_sin_venta", f"{len(sin_venta)} tienda(s) activas sin venta en {MESES[ult.month - 1]}", lista(sin_venta, 12) + ". Revisa si falta subir su información.", "cargar", len(sin_venta))
        usados = {a for (a,) in (await db.execute(select(func.distinct(VentaLinea.almacen)))).all()}
        sm = sorted(usados - {a.codigo for a in maestro})
        if sm:
            add("urgente", "sin_maestro", "Almacenes de ventas sin registrar", lista(sm) + ". No se pueden clasificar como tienda o e-commerce.", "almacenes", len(sm))
        # costos
        anio = date(ult.year, 1, 1)
        rows = (await db.execute(select(VentaLinea.cod_articulo, func.max(VentaLinea.descripcion), func.sum(VentaLinea.precio_total))
                .join(Almacen, Almacen.codigo == VentaLinea.almacen).where(func.lower(Almacen.tipo).like("sucursal%"), VentaLinea.fecha >= anio, VentaLinea.cod_articulo.is_not(None))
                .group_by(VentaLinea.cod_articulo))).all()
        costeados = {s for (s,) in (await db.execute(select(SkuInfo.sku).where(SkuInfo.costo.is_not(None)))).all()} | {s for (s,) in (await db.execute(select(Producto.sku).where(Producto.costo.is_not(None)))).all()}
        total = sum(float(n or 0) for _, _, n in rows if (n or 0) > 0)
        sin = sorted(((s, de, float(n or 0)) for s, de, n in rows if s not in costeados and (n or 0) > 0), key=lambda x: -x[2])
        if sin:
            pct = sum(x[2] for x in sin) / total * 100 if total else 0
            add("urgente", "costos", "Faltan costos por SKU", f"{len(sin)} SKUs vendidos en {ult.year} no tienen costo ({pct:.0f}% de la venta de tiendas). Sin costo no hay margen, utilidad ni matriz de rentabilidad. Mayores: " + lista((f"{s}" for s, _, _ in sin), 8) + ".", "costos", len(sin))
        n_cat = (await db.execute(select(func.count()).select_from(SkuInfo).where(SkuInfo.categoria.is_not(None)))).scalar_one()
        if not n_cat and rows:
            add("pendiente", "categorias", "Falta la clasificación de productos por categoría", "Hoy se usa el grupo de SAP (Motobombas, Generadores…). Para tener las categorías del reporte (Agricultura, Construcción, Bombeo…) agrega la columna Categoría en la carga de costos.", "costos")
        vend_ventas = {v for (v,) in (await db.execute(select(func.distinct(VentaLinea.vendedor)).where(VentaLinea.vendedor.is_not(None)))).all()}
        metas_v = {v for (v,) in (await db.execute(select(func.distinct(MetaVendedor.vendedor)))).all()}
        if not metas_v:
            add("atencion", "metas", "Faltan metas por vendedor", "No hay metas cargadas (hoja VENTAS OFFLINE).", "almacenes")
        elif len(metas_v) < 3:
            add("pendiente", "metas_pocas", "Metas por vendedor incompletas", f"Solo hay metas de {len(metas_v)} vendedor(es) ({lista(sorted(metas_v))}); en ventas aparecen {len(vend_ventas)} códigos de empleado. Confirma si la meta va por código de cliente o de empleado y completa la hoja.", "almacenes")
    # presupuesto
    n_pres = (await db.execute(select(func.count()).select_from(Presupuesto))).scalar_one()
    ref = ult or hoy
    if not n_pres:
        add("urgente", "presupuesto", "Falta el presupuesto", "Sube la hoja PRESUPUESTO del libro de sucursales.", "almacenes")
    else:
        mes = date(ref.year, ref.month, 1)
        con = {norm(s) for (s,) in (await db.execute(select(Presupuesto.sucursal).where(Presupuesto.mes == mes, Presupuesto.monto > 0))).all()}
        sinp = [a.nombre for a in tiendas if a.nombre and norm(a.nombre) not in con]
        if sinp:
            add("atencion", "presupuesto_tiendas", f"Tiendas sin presupuesto en {MESES[mes.month - 1]}", lista(sinp, 12), "almacenes", len(sinp))
        hasta = (await db.execute(select(func.max(Presupuesto.mes)))).scalar_one()
        if hasta and hasta < date(ref.year, 12, 1):
            add("pendiente", "presupuesto_anio", "El presupuesto no cubre todo el año", f"Llega hasta {MESES[hasta.month - 1]} {hasta.year}.", "almacenes")
    # historial
    n_hist = (await db.execute(select(func.count()).select_from(VentaHistorica))).scalar_one()
    if not n_hist:
        add("atencion", "historial", "Falta el historial del año anterior", "Sin él no hay comparativo contra el año anterior. Sube la hoja PRESUPUESTO 2025 VS 2026 TIENDA.", "almacenes")
    else:
        add("pendiente", "historial_anios", "Años anteriores", "El comparativo llega al año anterior. Si quieres ver 2021–2024 en el selector de año, falta su venta mensual por tienda.", "almacenes")
    # maestro: supervisores
    sinsup = [a.nombre for a in tiendas if not a.supervisor and a.nombre]
    if sinsup:
        add("atencion", "sin_supervisor", "Tiendas activas sin supervisor", lista(sinsup, 12), "almacenes", len(sinsup))
    # usuarios
    us = (await db.execute(select(Usuario).where(Usuario.activo.is_(True)))).scalars().all()
    por_rol = defaultdict(list)
    for x in us:
        por_rol[x.rol].append(x)
    sups = sorted({a.supervisor for a in tiendas if a.supervisor})
    sin_user = [s for s in sups if norm(s) not in {norm(x.nombre) for x in por_rol["supervisor"]}]
    if sin_user:
        add("pendiente", "usuarios_supervisor", "Supervisores sin usuario", lista(sin_user) + ". El usuario debe llamarse igual que en el maestro.", "usuarios", len(sin_user))
    for rol, txt_ in (("director_general", "Director general"), ("director_comercial", "Director comercial"), ("ecommerce", "E-commerce")):
        if not por_rol[rol]:
            add("pendiente", "usuarios_" + rol, f"No hay usuario de {txt_}", "Créalo en Usuarios para que vea su reporte.", "usuarios")
    # stock
    add("atencion", "stock", "Falta la fuente de stock", "El demo y el reporte de Power BI muestran existencias por sucursal (tabla Asecar). Define de dónde sale y cómo se extrae para poder cargarlo.", "pendiente_stock")
    orden = {"urgente": 0, "atencion": 1, "pendiente": 2}
    P.sort(key=lambda p: orden[p["nivel"]])
    return {"total": len(P), "urgentes": sum(1 for p in P if p["nivel"] == "urgente"), "pendientes": P}


# ---------- costos y categorias por SKU ----------
@router.get("/plantilla-costos")
async def plantilla_costos(u=Depends(admin), db: AsyncSession = Depends(get_db)):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = "Costos"
    ws.append(["SKU", "Descripción (solo referencia)", "Costo sin IVA", "Categoría"])
    ult = (await db.execute(select(func.max(VentaLinea.fecha)))).scalar_one()
    if ult:
        con = {s for (s,) in (await db.execute(select(SkuInfo.sku).where(SkuInfo.costo.is_not(None)))).all()}
        rows = (await db.execute(select(VentaLinea.cod_articulo, func.max(VentaLinea.descripcion), func.sum(VentaLinea.precio_total)).where(VentaLinea.cod_articulo.is_not(None)).group_by(VentaLinea.cod_articulo).order_by(func.sum(VentaLinea.precio_total).desc()))).all()
        for s, de, _ in rows:
            if s not in con:
                ws.append([s, de])
    for c, w in zip("ABCD", (20, 60, 16, 26)):
        ws.column_dimensions[c].width = w
    b = io.BytesIO(); wb.save(b); b.seek(0)
    return StreamingResponse(b, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="costos_por_sku.xlsx"'})


@router.post("/costos/importar")
async def importar_costos(archivo: UploadFile = File(...), u=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Excel o CSV con SKU y Costo sin IVA y/o Categoria. Crea o actualiza por SKU (lo vacio no cambia lo que ya hay)."""
    raw = await archivo.read()
    if (archivo.filename or "").lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        try:
            filas = [list(r) for r in load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True)]
        except Exception:
            raise HTTPException(400, "No pude abrir el archivo")
    else:
        t = raw.decode("utf-8-sig", errors="replace")
        filas = list(csv.reader(io.StringIO(t), delimiter=";" if t.count(";") > t.count(",") else ","))
    i0, cols = None, None
    for i, f in enumerate(filas[:10]):
        c = {norm(x): j for j, x in enumerate(f) if x not in (None, "")}
        if any(k in c for k in ("sku", "codigo", "cod_articulo", "clave")):
            i0, cols = i, c
            break
    if i0 is None:
        raise HTTPException(422, "La primera fila debe traer una columna SKU")
    ci = next(cols[k] for k in ("sku", "codigo", "cod_articulo", "clave") if k in cols)
    cc = next((cols[k] for k in cols if k.startswith("costo")), None)
    ct = next((cols[k] for k in ("categoria", "clasificacion", "categoria de producto") if k in cols), None)
    if cc is None and ct is None:
        raise HTTPException(422, "Trae al menos una columna Costo o Categoría")
    existentes = {x.sku: x for x in (await db.execute(select(SkuInfo))).scalars()}
    prod = {p.sku: p for p in (await db.execute(select(Producto))).scalars()}
    nuevos = actualizados = invalidos = en_catalogo = 0
    for f in filas[i0 + 1:]:
        sku = txt(f[ci] if ci < len(f) else None, 60)
        if not sku:
            continue
        costo = num(f[cc]) if cc is not None and cc < len(f) and f[cc] not in (None, "") else None
        if cc is not None and cc < len(f) and f[cc] not in (None, "") and (costo is None or costo <= 0):
            invalidos += 1
            continue
        cat = txt(f[ct], 60) if ct is not None and ct < len(f) else None
        if costo is None and not cat:
            continue
        x = existentes.get(sku)
        if not x:
            x = existentes[sku] = SkuInfo(sku=sku); db.add(x); nuevos += 1
        else:
            actualizados += 1
        if costo is not None:
            x.costo = costo
            if sku in prod:
                prod[sku].costo = costo; en_catalogo += 1
        if cat:
            x.categoria = cat
    await db.commit()
    return {"nuevos": nuevos, "actualizados": actualizados, "invalidos": invalidos, "actualizados_en_catalogo_de_descuentos": en_catalogo}
