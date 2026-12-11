"""Carga de ventas (reporte SAP / Consulta1) y maestro de almacenes. Solo admin."""
import io, unicodedata
from datetime import date, datetime
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy import select, delete, func, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario, Almacen, VentaLinea
from .seguridad import usuario_actual, exigir

router = APIRouter(prefix="/api/ventas", tags=["ventas"])


def admin(u: Usuario = Depends(usuario_actual)):
    exigir(u, "admin")
    return u


def norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return " ".join(s.replace("​", "").lower().split())


def txt(v, n=None):
    if v is None:
        return None
    s = str(v).replace("​", "").strip()
    return (s[:n] if n else s) or None


def num(v, default=None):
    if v is None or v == "":
        return default
    try:
        return float(str(v).replace("$", "").replace(",", "").strip())
    except ValueError:
        return default


def fecha_de(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()[:10]
    for f in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


async def leer_xlsx(archivo: UploadFile):
    if not (archivo.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Sube el archivo Excel (.xlsx) tal como sale del reporte")
    raw = await archivo.read()
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(413, "El archivo pesa mas de 25 MB; dividelo por periodos")
    try:
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    except Exception:
        raise HTTPException(400, "No pude abrir el archivo; verifica que sea un .xlsx valido")


def encabezado(filas, clave: str):
    """Busca la fila de encabezados (la que contiene `clave`) y devuelve (indice_fila, {nombre_normalizado: col})."""
    for i, f in enumerate(filas[:15]):
        cols = {norm(c): j for j, c in enumerate(f) if c not in (None, "")}
        if clave in cols:
            return i, cols
    return None, None


OBLIG = ["fecha de factura", "almacen", "cod_articulo", "docentry", "seriesname", "cantidad", "precio total de articulo"]


def parsear_ventas(filas):
    i0, cols = encabezado(filas, "fecha de factura")
    if i0 is None:
        raise HTTPException(422, "No encontre la columna FECHA DE FACTURA. Sube el export de ventas sin modificar el encabezado")
    faltan = [c.upper() for c in OBLIG if c not in cols]
    if faltan:
        raise HTTPException(422, "Faltan columnas en el archivo: " + ", ".join(faltan))
    g = lambda f, c: f[cols[c]] if c in cols and cols[c] < len(f) else None
    lineas, ignoradas, errores = [], 0, []
    for n, f in enumerate(filas[i0 + 1:], start=i0 + 2):
        if not any(x not in (None, "") for x in f):
            continue
        if norm(f[0]) == "total" or norm(f[0]).startswith("filtros"):
            ignoradas += 1
            continue
        fe = fecha_de(g(f, "fecha de factura"))
        alm, de, pt = txt(g(f, "almacen"), 40), g(f, "docentry"), num(g(f, "precio total de articulo"))
        if not fe or not alm or de in (None, "") or pt is None or num(g(f, "cantidad")) is None:
            errores.append(f"Fila {n}: falta fecha, almacen, DocEntry, cantidad o precio total")
            continue
        try:
            de = int(float(de))
        except ValueError:
            errores.append(f"Fila {n}: DocEntry no numerico")
            continue
        lineas.append(dict(
            fecha=fe, almacen=alm, serie=(txt(g(f, "seriesname"), 40) or ""), doc_entry=de, cod_fact=txt(g(f, "cod_fact"), 30),
            cod_cliente=txt(g(f, "cod_cliente"), 30), cliente=txt(g(f, "nombre de cliente"), 160), vendedor=txt(g(f, "nom_empleado"), 80),
            cod_articulo=txt(g(f, "cod_articulo"), 60), descripcion=txt(g(f, "descripcion"), 200), fabricante=txt(g(f, "fabricante"), 80),
            grupo=txt(g(f, "grupo"), 80), tipo_producto=txt(g(f, "tipoproducto"), 40), maquinaria=txt(g(f, "maquinaria"), 1),
            refaccion=txt(g(f, "refaccion"), 1), oferta=txt(g(f, "oferta"), 1), ciudad=txt(g(f, "ciudad"), 80), estado=txt(g(f, "estado"), 40),
            dias_credito=int(num(g(f, "dias credito"), 0) or 0), cantidad=num(g(f, "cantidad")), precio_total=pt,
            precio_descuento=num(g(f, "precio tras el descuento")), precio_unitario=num(g(f, "precio unitario"))))
    return lineas, ignoradas, errores


@router.post("/cargar")
async def cargar(archivo: UploadFile = File(...), confirmar: bool = False, u=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Sin confirmar: solo analiza y muestra que pasaria. Con confirmar=true: reemplaza los documentos que trae el archivo."""
    lineas, ignoradas, errores = parsear_ventas(await leer_xlsx(archivo))
    if not lineas:
        raise HTTPException(422, {"mensaje": "El archivo no trae lineas de venta validas", "errores": errores[:10]})
    docs = sorted({(l["doc_entry"], l["serie"]) for l in lineas})
    existentes = 0
    for i in range(0, len(docs), 500):
        existentes += (await db.execute(select(func.count(func.distinct(tuple_(VentaLinea.doc_entry, VentaLinea.serie))))
                                        .where(tuple_(VentaLinea.doc_entry, VentaLinea.serie).in_(docs[i:i + 500])))).scalar_one()
    conocidos = {c for (c,) in (await db.execute(select(Almacen.codigo))).all()}
    por_alm: dict = {}
    for l in lineas:
        a = por_alm.setdefault(l["almacen"], {"almacen": l["almacen"], "lineas": 0, "neto": 0.0, "registrado": l["almacen"] in conocidos})
        a["lineas"] += 1
        a["neto"] = round(a["neto"] + l["precio_total"], 2)
    fechas = [l["fecha"] for l in lineas]
    res = {"lineas": len(lineas), "documentos": len(docs), "documentos_a_reemplazar": existentes, "ignoradas": ignoradas,
           "desde": min(fechas).isoformat(), "hasta": max(fechas).isoformat(), "neto": round(sum(l["precio_total"] for l in lineas), 2),
           "almacenes": sorted(por_alm.values(), key=lambda a: -a["neto"]), "errores": errores[:10], "n_errores": len(errores),
           "sin_maestro": [a["almacen"] for a in por_alm.values() if not a["registrado"]], "aplicado": False}
    if not confirmar:
        return res
    if errores:
        raise HTTPException(422, {"mensaje": f"Hay {len(errores)} filas con error; corrige el archivo antes de cargar", "errores": errores[:10]})
    for i in range(0, len(docs), 500):
        await db.execute(delete(VentaLinea).where(tuple_(VentaLinea.doc_entry, VentaLinea.serie).in_(docs[i:i + 500])))
    db.add_all([VentaLinea(**l, cargado_por=u.usuario) for l in lineas])
    await db.commit()
    res["aplicado"] = True
    return res


@router.get("/cargas")
async def cargas(u=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Lo que ya esta cargado, por dia: para saber que falta subir."""
    q = (select(VentaLinea.fecha, func.count(func.distinct(VentaLinea.almacen)), func.count(), func.sum(VentaLinea.precio_total),
                func.max(VentaLinea.cargado_en))
         .group_by(VentaLinea.fecha).order_by(VentaLinea.fecha.desc()).limit(60))
    return [{"fecha": f.isoformat(), "almacenes": a, "lineas": n, "neto": round(float(t or 0), 2), "cargado": c.isoformat() if c else None}
            for f, a, n, t, c in (await db.execute(q)).all()]


# ---------- maestro de almacenes ----------
@router.get("/almacenes")
async def almacenes(u=Depends(admin), db: AsyncSession = Depends(get_db)):
    maestro = (await db.execute(select(Almacen).order_by(Almacen.codigo))).scalars().all()
    usados = {a for (a,) in (await db.execute(select(func.distinct(VentaLinea.almacen)))).all()}
    cods = {m.codigo for m in maestro}
    return {"maestro": [{c: getattr(m, c) for c in ("codigo", "nombre", "ciudad", "estado", "supervisor", "estatus", "tipo", "clasificacion")} for m in maestro],
            "sin_maestro": sorted(usados - cods)}


@router.post("/almacenes/importar")
async def importar_almacenes(archivo: UploadFile = File(...), u=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Tabla ALMACENES del modelo: crea o actualiza por codigo (ALMACEN). Columnas reconocidas: ALMACEN, Nombre de almacen, CIUDAD, ESTADO, SUPERVISOR, ESTATUS, TIPO DE ALMACEN, CLASIFICACION."""
    filas = await leer_xlsx(archivo)
    i0, cols = encabezado(filas, "almacen")
    if i0 is None:
        raise HTTPException(422, "No encontre la columna ALMACEN en el encabezado")
    pick = lambda f, *ns: next((txt(f[cols[n]]) for n in ns if n in cols and cols[n] < len(f) and f[cols[n]] not in (None, "")), None)
    creados = actualizados = 0
    for f in filas[i0 + 1:]:
        cod = pick(f, "almacen")
        if not cod:
            continue
        cod = cod[:40]
        a = await db.get(Almacen, cod)
        if not a:
            a = Almacen(codigo=cod)
            db.add(a)
            creados += 1
        else:
            actualizados += 1
        a.nombre = pick(f, "nombre de almacen", "nombre")
        a.ciudad = pick(f, "ciudad")
        a.estado = pick(f, "estado")
        a.supervisor = pick(f, "supervisor")
        a.estatus = pick(f, "estatus")
        a.tipo = pick(f, "tipo de almacen", "tipo")
        a.clasificacion = pick(f, "clasificacion")
    await db.commit()
    return {"creados": creados, "actualizados": actualizados}


@router.get("/plantilla-almacenes")
async def plantilla_almacenes(u=Depends(admin), db: AsyncSession = Depends(get_db)):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "ALMACENES"
    ws.append(["ALMACEN", "Nombre de almacén", "CIUDAD", "ESTADO", "SUPERVISOR", "ESTATUS", "TIPO DE ALMACEN", "CLASIFICACION"])
    usados = [a for (a,) in (await db.execute(select(func.distinct(VentaLinea.almacen)).order_by(VentaLinea.almacen))).all()]
    for a in usados:
        ws.append([a])
    for c in "ABCDEFGH":
        ws.column_dimensions[c].width = 22
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    return StreamingResponse(b, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": 'attachment; filename="almacenes.xlsx"'})
