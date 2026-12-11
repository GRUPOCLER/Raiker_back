import asyncio, json, os
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, func, text
from .database import engine, Base, AsyncSessionLocal
from .models import Usuario, Sucursal, Producto
from .seguridad import hash_pw
from .servicios import vencer
from . import routers_auth, routers_admin, routers_solicitudes, routers_ventas, routers_reportes, routers_ecommerce, routers_rentabilidad, routers_pendientes

SUCURSALES = ["ACAYUCAN", "APIZACO", "ATLIXCO", "BOCA", "BOTICARIA", "BOULEVARD", "CANCUN", "CARDEL", "CARDENAS",
 "CBA. AVENIDA", "CBA. ESQUINA", "CD. ISLA", "COATZA", "COSAMALOAPAN", "DIAZ MIRON", "EMILIANO ZAPATA", "GUADALAJARA",
 "IZUCAR", "LAS CHOAPAS", "LOMA BONITA", "MALIBRAN", "MARTINEZ", "MERIDA CANEK", "MERIDA CENTRO", "OAXACA", "ORIZABA",
 "PACHUCA", "PAPANTLA", "PEROTE", "PUEBLA", "SALINA CRUZ", "SAN ANDRES", "TECAMACHALCO", "TEHUACAN AVE", "TEHUACAN BLVD.",
 "TEJERIA", "TENOSIQUE", "TEXMELUCAN", "TIERRA BLANCA", "TIZAYUCA", "TLALNEPANTLA", "TUXPAN", "TUXTEPEC", "VER NORTE",
 "VILLAHERMOSA", "XALAPA", "XALAPA 2"]


async def sembrar():
    async with AsyncSessionLocal() as db:
        if not (await db.execute(select(func.count()).select_from(Sucursal))).scalar_one():
            db.add_all([Sucursal(nombre=n) for n in SUCURSALES])
        if not (await db.execute(select(func.count()).select_from(Producto))).scalar_one():
            f = Path(__file__).resolve().parent.parent / "data" / "catalogo.json"
            for r in json.loads(f.read_text(encoding="utf-8")):
                db.add(Producto(sku=r["sku"], descripcion=r["descripcion"], original=r["original"], grupo=r["grupo"],
                                familia=r["familia"], revisar=r["revisar"]))
        if not (await db.execute(select(func.count()).select_from(Usuario))).scalar_one():
            nom = os.getenv("ADMIN_USER", "admin").strip().lower()
            pw = os.getenv("ADMIN_PASSWORD")
            if pw:
                db.add(Usuario(usuario=nom, nombre="Administrador", rol="admin", password_hash=hash_pw(pw)))
            else:
                print("AVISO: define ADMIN_PASSWORD para crear el primer administrador")
        await db.commit()


async def ciclo_vencimiento():
    while True:
        await asyncio.sleep(60)
        if ESTADO["bd"] != "ok":
            continue
        try:
            async with AsyncSessionLocal() as db:
                await vencer(db)
        except Exception as e:  # noqa
            print("vencimiento:", e)
        await asyncio.sleep(240)


ESTADO = {"bd": "iniciando", "error": None}


async def iniciar_bd():
    """No bloquea el arranque: reintenta hasta que la BD responda, para que el healthcheck de Railway pase."""
    for i in range(30):
        try:
            async with engine.begin() as c:
                await c.run_sync(Base.metadata.create_all)
                # create_all no agrega columnas a tablas existentes
                await c.execute(text("ALTER TABLE solicitudes ADD COLUMN IF NOT EXISTS cp VARCHAR(5)"))
                await c.execute(text("ALTER TABLE solicitudes ADD COLUMN IF NOT EXISTS preautorizada BOOLEAN DEFAULT FALSE"))
                await c.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS tipo VARCHAR(12) DEFAULT 'equipo'"))
                await c.execute(text("UPDATE productos SET tipo='equipo' WHERE tipo IS NULL"))
                await c.execute(text("ALTER TABLE partidas ADD COLUMN IF NOT EXISTS tipo VARCHAR(12)"))
                await c.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS costo NUMERIC(14,2)"))
                await c.execute(text("ALTER TABLE solicitudes ADD COLUMN IF NOT EXISTS semaforo VARCHAR(10)"))
                await c.execute(text("ALTER TABLE solicitudes ADD COLUMN IF NOT EXISTS margen_pct NUMERIC(6,2)"))
                await c.execute(text("UPDATE solicitudes SET estado='guardada' WHERE estado='pendiente'"))
            await sembrar()
            ESTADO.update(bd="ok", error=None)
            return
        except Exception as e:  # noqa
            ESTADO.update(bd="error", error=f"{type(e).__name__}: {str(e)[:300]}")
            print("BD no disponible (intento %d): %s" % (i + 1, ESTADO["error"]), flush=True)
            await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app):
    faltan = [v for v in ("DATABASE_URL", "JWT_SECRET", "ADMIN_PASSWORD") if not os.getenv(v)]
    if faltan:
        print("AVISO: faltan variables de entorno:", ", ".join(faltan), flush=True)
    t1 = asyncio.create_task(iniciar_bd())
    t2 = asyncio.create_task(ciclo_vencimiento())
    yield
    t1.cancel(); t2.cancel()


app = FastAPI(title="Raiker - Solicitud de descuentos", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o for o in os.getenv("CORS_ORIGINS", "*").split(",") if o],
                   allow_methods=["*"], allow_headers=["*"])
for r in (routers_auth.router, routers_admin.router, routers_solicitudes.router, routers_ventas.router, routers_reportes.router, routers_ecommerce.router, routers_rentabilidad.router, routers_pendientes.router):
    app.include_router(r)


@app.get("/")
async def salud():
    return {"ok": True}


@app.get("/api/salud")
async def salud_detalle():
    """Diagnostico sin secretos: que variables existen y si la BD responde."""
    return {"bd": ESTADO["bd"], "error_bd": ESTADO["error"],
            "variables": {v: bool(os.getenv(v)) for v in ("DATABASE_URL", "JWT_SECRET", "ADMIN_PASSWORD", "CORS_ORIGINS")}}
