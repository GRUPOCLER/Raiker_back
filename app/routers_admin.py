import csv, io
from fastapi.responses import StreamingResponse
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from pydantic import BaseModel
from sqlalchemy import select, delete, or_, func
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from datetime import date
from .models import Usuario, Sucursal, Zona, Margen, Producto, Preautorizado, Config, ROLES
from .servicios import config_semaforo
from .seguridad import usuario_actual, exigir, hash_pw

router = APIRouter(prefix="/api", tags=["admin"])


def admin(u: Usuario = Depends(usuario_actual)):
    exigir(u, "admin")
    return u


# ---------- catalogo (lectura para todos) ----------
@router.get("/productos")
async def productos(q: str = "", grupo: str = "", familia: str = "", tipo: str = "", limite: int = Query(20, le=300), u: Usuario = Depends(usuario_actual),
                    db: AsyncSession = Depends(get_db)):
    qs = select(Producto).order_by(Producto.sku).limit(limite)
    if grupo:
        qs = qs.where(Producto.grupo == grupo)
    if familia:
        qs = qs.where(Producto.familia == familia)
    if tipo:
        qs = qs.where(Producto.tipo == tipo)
    for t in q.split():
        like = f"%{t}%"
        qs = qs.where(or_(Producto.sku.ilike(like), Producto.descripcion.ilike(like)))
    return [{"sku": p.sku, "descripcion": p.descripcion, "grupo": p.grupo, "familia": p.familia, "tipo": p.tipo or "equipo",
             "precio_lista": float(p.precio_lista) if p.precio_lista is not None else None}
            for p in (await db.execute(qs)).scalars()]


TIPOS = ("equipo", "accesorio", "refaccion")


@router.get("/catalogo/tipos")
async def tipos(u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    """Cuantos productos hay por tipo; el formulario solo ofrece los tipos que existen."""
    rows = (await db.execute(select(Producto.tipo, func.count()).group_by(Producto.tipo))).all()
    out = {t: 0 for t in TIPOS}
    for t, n in rows:
        out[t or "equipo"] = out.get(t or "equipo", 0) + n
    return out


@router.get("/catalogo/arbol")
async def arbol(tipo: str = "", u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    qs = select(Producto.grupo, Producto.familia).distinct().order_by(Producto.grupo, Producto.familia)
    if tipo:
        qs = qs.where(Producto.tipo == tipo)
    rows = (await db.execute(qs)).all()
    out: dict = {}
    for g, f in rows:
        out.setdefault(g, []).append(f)
    return [{"grupo": g, "familias": fs} for g, fs in out.items()]


class PreIn(BaseModel):
    nombre: str
    tipo: str
    clave: str
    pct: float
    desde: date | None = None
    hasta: date | None = None
    activo: bool = True


def pre_out(r: Preautorizado):
    return {"id": r.id, "nombre": r.nombre, "tipo": r.tipo, "clave": r.clave, "pct": float(r.pct),
            "desde": r.desde, "hasta": r.hasta, "activo": r.activo}


@router.get("/preautorizados")
async def preautorizados(u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    return [pre_out(r) for r in (await db.execute(select(Preautorizado).order_by(Preautorizado.tipo, Preautorizado.clave))).scalars()]


async def validar_pre(db, d: PreIn):
    if d.tipo not in ("sku", "familia", "grupo"):
        raise HTTPException(400, "El alcance debe ser SKU, familia o grupo")
    if not d.nombre.strip() or not d.clave.strip():
        raise HTTPException(400, "Captura el nombre y el alcance")
    if not (0 < d.pct <= 100):
        raise HTTPException(400, "El porcentaje debe ser mayor a 0 y hasta 100")
    if d.desde and d.hasta and d.hasta < d.desde:
        raise HTTPException(400, "La vigencia final no puede ser anterior a la inicial")
    existe = {"sku": (await db.get(Producto, d.clave.strip())) is not None,
              "familia": bool((await db.execute(select(Producto.sku).where(Producto.familia == d.clave.strip()).limit(1))).first()),
              "grupo": bool((await db.execute(select(Producto.sku).where(Producto.grupo == d.clave.strip()).limit(1))).first())}[d.tipo]
    if not existe:
        raise HTTPException(400, f"No existe {d.tipo} '{d.clave.strip()}' en el catálogo")


@router.post("/admin/preautorizados")
async def crear_pre(d: PreIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    await validar_pre(db, d)
    r = Preautorizado(nombre=d.nombre.strip(), tipo=d.tipo, clave=d.clave.strip(), pct=d.pct, desde=d.desde, hasta=d.hasta, activo=d.activo)
    db.add(r)
    await db.commit()
    return pre_out(r)


@router.put("/admin/preautorizados/{rid}")
async def editar_pre(rid: int, d: PreIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    r = await db.get(Preautorizado, rid)
    if not r:
        raise HTTPException(404, "No existe")
    await validar_pre(db, d)
    r.nombre, r.tipo, r.clave, r.pct, r.desde, r.hasta, r.activo = d.nombre.strip(), d.tipo, d.clave.strip(), d.pct, d.desde, d.hasta, d.activo
    await db.commit()
    return pre_out(r)


@router.get("/sucursales")
async def sucursales(u: Usuario = Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    zs = {z.id: z.nombre for z in (await db.execute(select(Zona))).scalars()}
    return [{"id": s.id, "nombre": s.nombre, "zona_id": s.zona_id, "zona": zs.get(s.zona_id), "activa": s.activa}
            for s in (await db.execute(select(Sucursal).order_by(Sucursal.nombre))).scalars()]


# ---------- administracion ----------
class UsuarioIn(BaseModel):
    usuario: str
    nombre: str
    correo: str | None = None
    rol: str
    sucursal_id: int | None = None
    zona_id: int | None = None
    activo: bool = True
    password: str | None = None


def validar_usuario(d: UsuarioIn):
    if d.rol not in ROLES:
        raise HTTPException(400, "Rol no válido")
    if d.rol in ("sucursal", "gerente") and not d.sucursal_id:
        raise HTTPException(400, "Este rol requiere una sucursal")
    if d.rol == "encargado" and not d.zona_id:
        raise HTTPException(400, "El encargado requiere una zona")


def out(u: Usuario):
    return {"id": u.id, "usuario": u.usuario, "nombre": u.nombre, "correo": u.correo, "rol": u.rol,
            "sucursal_id": u.sucursal_id, "zona_id": u.zona_id, "activo": u.activo}


@router.get("/admin/usuarios")
async def usuarios(_=Depends(admin), db: AsyncSession = Depends(get_db)):
    return [out(u) for u in (await db.execute(select(Usuario).order_by(Usuario.nombre))).scalars()]


async def un_gerente(db, d: UsuarioIn, uid: int | None):
    if d.rol == "gerente" and d.activo:
        q = select(Usuario.id).where(Usuario.rol == "gerente", Usuario.sucursal_id == d.sucursal_id, Usuario.activo)
        if uid:
            q = q.where(Usuario.id != uid)
        if (await db.execute(q)).first():
            raise HTTPException(400, "Esa sucursal ya tiene gerente; desactivalo o cambialo primero")


@router.post("/admin/usuarios")
async def crear_usuario(d: UsuarioIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    validar_usuario(d)
    if not d.password or len(d.password) < 8:
        raise HTTPException(400, "La contraseña inicial debe tener al menos 8 caracteres")
    nom = d.usuario.strip().lower()
    if (await db.execute(select(Usuario.id).where(Usuario.usuario == nom))).first():
        raise HTTPException(400, "Ese usuario ya existe")
    await un_gerente(db, d, None)
    u = Usuario(usuario=nom, nombre=d.nombre.strip(), correo=d.correo, rol=d.rol, sucursal_id=d.sucursal_id,
                zona_id=d.zona_id, activo=d.activo, password_hash=hash_pw(d.password), debe_cambiar=True)
    db.add(u)
    await db.commit()
    return out(u)


@router.put("/admin/usuarios/{uid}")
async def editar_usuario(uid: int, d: UsuarioIn, a=Depends(admin), db: AsyncSession = Depends(get_db)):
    validar_usuario(d)
    u = await db.get(Usuario, uid)
    if not u:
        raise HTTPException(404, "No existe")
    if u.id == a.id and (not d.activo or d.rol != "admin"):
        raise HTTPException(400, "No puedes quitarte tu propio acceso de administrador")
    await un_gerente(db, d, uid)
    u.nombre, u.correo, u.rol, u.sucursal_id, u.zona_id, u.activo = d.nombre.strip(), d.correo, d.rol, d.sucursal_id, d.zona_id, d.activo
    if d.password:
        if len(d.password) < 8:
            raise HTTPException(400, "La contraseña debe tener al menos 8 caracteres")
        u.password_hash, u.debe_cambiar = hash_pw(d.password), True
    await db.commit()
    return out(u)


class ZonaIn(BaseModel):
    nombre: str


@router.get("/admin/zonas")
async def zonas(_=Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    return [{"id": z.id, "nombre": z.nombre} for z in (await db.execute(select(Zona).order_by(Zona.nombre))).scalars()]


@router.post("/admin/zonas")
async def crear_zona(d: ZonaIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    n = d.nombre.strip()
    if not n:
        raise HTTPException(400, "Escribe el nombre de la zona")
    if (await db.execute(select(Zona.id).where(func.lower(Zona.nombre) == n.lower()))).first():
        raise HTTPException(400, "Esa zona ya existe")
    z = Zona(nombre=n)
    db.add(z)
    await db.commit()
    return {"id": z.id, "nombre": z.nombre}


class SucursalIn(BaseModel):
    zona_id: int | None = None
    activa: bool = True


@router.put("/admin/sucursales/{sid}")
async def editar_sucursal(sid: int, d: SucursalIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    s = await db.get(Sucursal, sid)
    if not s:
        raise HTTPException(404, "No existe")
    s.zona_id, s.activa = d.zona_id, d.activa
    await db.commit()
    return {"ok": True}


class MargenIn(BaseModel):
    tipo: str
    clave: str
    descuento_max_pct: float


@router.get("/admin/margenes")
async def margenes(_=Depends(usuario_actual), db: AsyncSession = Depends(get_db)):
    grupos = [r[0] for r in (await db.execute(select(Producto.grupo).distinct().order_by(Producto.grupo))).all()]
    fams = [{"grupo": g, "familia": f} for g, f in
            (await db.execute(select(Producto.grupo, Producto.familia).distinct().order_by(Producto.grupo, Producto.familia))).all()]
    ms = [{"tipo": m.tipo, "clave": m.clave, "descuento_max_pct": float(m.descuento_max_pct)}
          for m in (await db.execute(select(Margen))).scalars()]
    return {"grupos": grupos, "familias": fams, "margenes": ms}


@router.put("/admin/margenes")
async def guardar_margenes(items: list[MargenIn], _=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Reemplaza todas las reglas. Se omiten las que vengan vacias."""
    for m in items:
        if m.tipo not in ("general", "grupo", "familia") or not (0 <= m.descuento_max_pct <= 100):
            raise HTTPException(400, "Regla de margen no valida (0 a 100 %)")
    await db.execute(delete(Margen))
    for m in items:
        db.add(Margen(tipo=m.tipo, clave="*" if m.tipo == "general" else m.clave, descuento_max_pct=m.descuento_max_pct))
    await db.commit()
    return {"ok": True, "reglas": len(items)}


class ConfigIn(BaseModel):
    margen_minimo: float
    margen_recomendado: float


@router.get("/admin/semaforo")
async def get_semaforo(_=Depends(admin), db: AsyncSession = Depends(get_db)):
    return await config_semaforo(db)


@router.put("/admin/semaforo")
async def put_semaforo(d: ConfigIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    if not (-100 <= d.margen_minimo <= 100 and -100 <= d.margen_recomendado <= 100):
        raise HTTPException(400, "Los márgenes deben estar entre -100 y 100")
    if d.margen_recomendado < d.margen_minimo:
        raise HTTPException(400, "El margen recomendado no puede ser menor al mínimo")
    for k, v in (("margen_minimo", d.margen_minimo), ("margen_recomendado", d.margen_recomendado)):
        c = await db.get(Config, k)
        if c:
            c.valor = v
        else:
            db.add(Config(clave=k, valor=v))
    await db.commit()
    return {"ok": True}


class RevisionIn(BaseModel):
    descripcion: str
    grupo: str
    familia: str
    revisar: bool = False
    tipo: str = "equipo"


@router.get("/admin/catalogo")
async def catalogo(q: str = "", tipo: str = "", solo_revisar: bool = False, limite: int = Query(100, le=500),
                   _=Depends(admin), db: AsyncSession = Depends(get_db)):
    qs = select(Producto).order_by(Producto.sku).limit(limite)
    if solo_revisar:
        qs = qs.where(Producto.revisar)
    if tipo:
        qs = qs.where(Producto.tipo == tipo)
    for t in q.split():
        qs = qs.where(or_(Producto.sku.ilike(f"%{t}%"), Producto.descripcion.ilike(f"%{t}%")))
    tot = (await db.execute(select(func.count()).select_from(Producto).where(Producto.revisar))).scalar_one()
    return {"por_revisar": tot, "items": [{"sku": p.sku, "descripcion": p.descripcion, "original": p.original,
            "grupo": p.grupo, "familia": p.familia, "revisar": p.revisar, "tipo": p.tipo or "equipo",
            "precio_lista": float(p.precio_lista) if p.precio_lista is not None else None}
            for p in (await db.execute(qs)).scalars()]}


@router.put("/admin/catalogo/{sku}")
async def revisar_producto(sku: str, d: RevisionIn, _=Depends(admin), db: AsyncSession = Depends(get_db)):
    p = await db.get(Producto, sku)
    if not p:
        raise HTTPException(404, "No existe")
    if d.tipo not in TIPOS:
        raise HTTPException(400, "El tipo debe ser equipo, accesorio o refaccion")
    p.descripcion, p.grupo, p.familia, p.revisar = d.descripcion.strip(), d.grupo.strip(), d.familia.strip(), d.revisar
    p.tipo = d.tipo
    await db.commit()
    return {"ok": True}


@router.get("/admin/plantilla")
async def plantilla(modo: str = "vacia", _=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Plantilla xlsx para cargar tipo, precio y costo. modo=catalogo la trae con los productos y valores actuales."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws = wb.active
    ws.title = "Productos"
    ws.append(["SKU", "Descripcion (solo referencia)", "Tipo", "Precio con IVA", "Costo sin IVA"])
    if modo == "catalogo":
        for p in (await db.execute(select(Producto).order_by(Producto.sku))).scalars():
            ws.append([p.sku, p.descripcion, p.tipo or "equipo",
                       float(p.precio_lista) if p.precio_lista is not None else None,
                       float(p.costo) if p.costo is not None else None])
    else:
        ws.append(["EJEMPLO-001", "Producto de ejemplo (borra esta fila)", "equipo", 11600, 8000])
        ws.append(["EJEMPLO-002", "Refaccion de ejemplo (borra esta fila)", "refaccion", 580, 300])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="4E8F2F")
    for col, w in zip("ABCDE", (18, 60, 14, 16, 16)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    dv = DataValidation(type="list", formula1='"equipo,accesorio,refaccion"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add("C2:C20000")
    for r in ws.iter_rows(min_row=2, min_col=4, max_col=5):
        for c in r:
            c.number_format = "#,##0.00"
    ins = wb.create_sheet("Instrucciones")
    for t in ["Como cargar la lista de productos",
              "1. SKU: debe existir en el catalogo; los que no existan se omiten y se listan al importar.",
              "2. Tipo: equipo, accesorio o refaccion (si lo dejas vacio no cambia).",
              "3. Precio con IVA: precio de lista, IVA incluido, en MXN (si lo dejas vacio no cambia).",
              "4. Costo sin IVA: costo del producto sin IVA, en MXN. Se usa para el semaforo de margen (si lo dejas vacio no cambia).",
              "5. La descripcion es solo para que identifiques el producto; no se importa.",
              "6. Puedes subir solo las columnas que necesites; la fila 1 debe conservar los encabezados.",
              "7. Importa el archivo en Administracion > Lista de precios."]:
        ins.append([t])
    ins["A1"].font = Font(bold=True, size=13)
    ins.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    nombre = "catalogo_actual.xlsx" if modo == "catalogo" else "plantilla_productos.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


@router.post("/admin/precios/importar")
async def importar_precios(archivo: UploadFile = File(...), _=Depends(admin), db: AsyncSession = Depends(get_db)):
    """Excel o CSV con SKU y Precio (IVA incluido) y/o Costo (sin IVA); columna Tipo opcional (equipo, accesorio, refaccion)."""
    raw = await archivo.read()
    filas = []
    if (archivo.filename or "").lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
        filas = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        txt = raw.decode("utf-8-sig", errors="replace")
        filas = list(csv.reader(io.StringIO(txt), delimiter=";" if txt.count(";") > txt.count(",") else ","))
    if not filas:
        raise HTTPException(400, "El archivo esta vacio")
    enc = [str(c or "").strip().lower() for c in filas[0]]
    try:
        i_sku = next(i for i, c in enumerate(enc) if c in ("sku", "codigo", "clave"))
    except StopIteration:
        raise HTTPException(400, "El archivo debe traer una columna SKU en la primera fila")
    i_pre = next((i for i, c in enumerate(enc) if c.startswith("precio")), None)
    i_cos = next((i for i, c in enumerate(enc) if c.startswith("costo")), None)
    if i_pre is None and i_cos is None:
        raise HTTPException(400, "El archivo debe traer una columna Precio y/o una columna Costo")
    i_tipo = next((i for i, c in enumerate(enc) if c == "tipo"), None)
    norm = {"equipo": "equipo", "equipos": "equipo", "accesorio": "accesorio", "accesorios": "accesorio",
            "refaccion": "refaccion", "refacciones": "refaccion", "refacción": "refaccion"}
    def num(v):
        x = float(str(v).replace("$", "").replace(",", "").strip())
        assert x > 0
        return x

    ok, omitidos, con_costo = 0, [], 0
    for f in filas[1:]:
        if len(f) <= i_sku or f[i_sku] in (None, ""):
            continue
        sku = str(f[i_sku]).strip()
        p = await db.get(Producto, sku)
        if not p:
            omitidos.append(f"{sku}: SKU no existe en el catalogo")
            continue
        tocado = False
        for idx, campo, nombre in ((i_pre, "precio_lista", "precio"), (i_cos, "costo", "costo")):
            if idx is None or idx >= len(f) or f[idx] in (None, ""):
                continue
            try:
                setattr(p, campo, num(f[idx]))
                tocado = True
                con_costo += campo == "costo"
            except Exception:
                omitidos.append(f"{sku}: {nombre} no válido")
        if i_tipo is not None and i_tipo < len(f) and f[i_tipo]:
            t = norm.get(str(f[i_tipo]).strip().lower())
            if t:
                p.tipo = t
                tocado = True
            else:
                omitidos.append(f"{sku}: tipo '{f[i_tipo]}' no válido (equipo, accesorio o refaccion)")
        ok += tocado
    await db.commit()
    return {"actualizados": ok, "costos": con_costo, "omitidos": len(omitidos), "detalle_omitidos": omitidos[:50]}
