import os
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import DeclarativeBase, sessionmaker


def normalizar_url(raw: str) -> str:
    """Acepta postgres:// y postgresql:// (Railway) y quita parametros que asyncpg no entiende (sslmode)."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    for pref in ("postgres://", "postgresql://", "postgresql+psycopg2://"):
        if raw.startswith(pref):
            raw = "postgresql+asyncpg://" + raw[len(pref):]
            break
    u = make_url(raw)
    q = dict(u.query)
    ssl = q.pop("sslmode", None)
    q.pop("channel_binding", None)
    if ssl in ("require", "verify-ca", "verify-full") and "ssl" not in q:
        q["ssl"] = "require"
    return u.set(query=q).render_as_string(hide_password=False)


DATABASE_URL = normalizar_url(os.getenv("DATABASE_URL", ""))
# Si falta DATABASE_URL la app arranca igual (para que /api/salud diga que falta) y falla solo al usar la BD.
engine = create_async_engine(DATABASE_URL or "postgresql+asyncpg://sin-configurar/sin-configurar", echo=False, pool_pre_ping=True)
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with AsyncSessionLocal() as s:
        yield s
