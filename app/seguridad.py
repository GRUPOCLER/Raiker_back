import os, secrets
from datetime import datetime, timedelta, timezone
import bcrypt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwt, JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from .database import get_db
from .models import Usuario

SECRET = os.getenv("JWT_SECRET") or secrets.token_hex(32)  # sin JWT_SECRET las sesiones se pierden al reiniciar
ALG = "HS256"
bearer = HTTPBearer(auto_error=False)


def hash_pw(p: str) -> str:
    return bcrypt.hashpw(p.encode()[:72], bcrypt.gensalt()).decode()


def check_pw(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode()[:72], h.encode())
    except ValueError:
        return False


def crear_token(uid: int) -> str:
    return jwt.encode({"sub": str(uid), "exp": datetime.now(timezone.utc) + timedelta(hours=12)}, SECRET, ALG)


async def usuario_actual(cred: HTTPAuthorizationCredentials | None = Depends(bearer),
                         db: AsyncSession = Depends(get_db)) -> Usuario:
    if not cred:
        raise HTTPException(401, "Sesión requerida")
    try:
        uid = int(jwt.decode(cred.credentials, SECRET, [ALG])["sub"])
    except (JWTError, KeyError, ValueError):
        raise HTTPException(401, "Sesión vencida")
    u = (await db.execute(select(Usuario).where(Usuario.id == uid))).scalar_one_or_none()
    if not u or not u.activo:
        raise HTTPException(401, "Usuario inactivo")
    return u


def exigir(u: Usuario, *roles: str):
    if u.rol not in roles and u.rol != "admin":
        raise HTTPException(403, "No tienes permiso para esta acción")
